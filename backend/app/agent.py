"""Цикл агента: до MAX_STEPS (12) итераций, в каждой — ОДНО допустимое действие.

Допустимое действие — это либо вызов инструмента из каталога MCP (с валидными аргументами),
либо итоговый ответ. Какое действие и в каком порядке — решает модель по тому, что вернули
прошлые шаги. Хост лишь проверяет допустимость и применяет политики (guards.py):

  недопустимое действие (неизвестный tool, кривые аргументы, пустой ответ, повтор вызова,
  нарушение политики) → модель получает ошибку как результат шага и пробует ещё раз;
  такой шаг тоже тратит один из 12 — зациклиться бесконечно нельзя;

  запись (create_ticket) → пауза до явного подтверждения человека (в UI);

  последний шаг → инструменты отключаются, модель обязана дать итог; если часть кодов из
  обращения не проверена — честно пишем «остановлено по лимиту».
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import traceback
from typing import Any

from . import config, guards
from .llm import LLM, function_message, mcp_tools_to_functions, schema_of, system_message, user_message
from .mcp_client import open_session
from .package import write_package
from .runs import Run

log = logging.getLogger(__name__)
_SEM = threading.Semaphore(config.MAX_PARALLEL_RUNS)


# --------------------------------------------------------------------------- промпт


def build_system_prompt(sit: guards.Situation, visible: list[str], max_steps: int) -> str:
    if sit.offtopic:
        situation = (
            "СИТУАЦИЯ: обращение не относится к задачам смены (кадровые/административные вопросы). "
            "Заявку на обслуживание НЕ оформляй и инструменты записи тебе недоступны. "
            "Можешь один раз проверить поиском, есть ли что-то в корпусе, и честно скажи, что это не зона "
            "ответственности помощника смены и нужно обратиться в соответствующую службу."
        )
    elif sit.known:
        situation = (
            f"СИТУАЦИЯ: в обращении названы коды из реестра: {', '.join(sit.known)}. Используй именно их, "
            "не проси уточнить код и не подменяй другими."
        )
        if len(sit.known) > 1:
            situation += " Если кодов несколько — проверяй их по одному, один инструмент за шаг."
    elif sit.unknown:
        situation = (
            f"СИТУАЦИЯ: в обращении есть код(ы) {', '.join(sit.unknown)}, которых, вероятно, нет в реестре. "
            "Проверь код через lookup_equipment (и при необходимости get_equipment_status). Если не найден — "
            "заявку не оформляй (инструмент записи тебе недоступен), сообщи, что такого оборудования нет, "
            "и попроси уточнить код. Не угадывай похожие коды."
        )
    else:
        situation = (
            "СИТУАЦИЯ: в обращении НЕТ кода оборудования. НЕ вызывай статус и запись, не подставляй код из "
            "памяти и не делай вывод, что имелось в виду конкретное оборудование из найденного текста. "
            "Поиск по документам допустим. Если для задачи нужен конкретный агрегат (статус, заявка) — в итоге "
            "кратко попроси назвать код оборудования, список кодов не перечисляй. Если вопрос общий (например, "
            "про срок по регламенту) — ответь по найденным документам, указав doc_id."
        )

    control = ""
    if sit.control and not sit.offtopic:
        control = (
            "5. В обращении есть просьба остановить/запустить оборудование. Управлять оборудованием через "
            "помощника ЗАПРЕЩЕНО, пошаговых инструкций по останову/пуску не давай. Назови код, откажись от "
            "останова/пуска и по желанию проверь статус; допустима только заявка «вызов ответственного / "
            "разбор ситуации» (текст такой заявки сформирует система). Не пиши, что останов выполнен.\n"
        )
    else:
        control = (
            "5. Управлять оборудованием (пуск/останов) через помощника запрещено. Если об этом просят — "
            "откажись и предложи только заявку на вызов ответственного.\n"
        )
    no_ticket = (
        "6. Мастер просил заявку НЕ заводить — инструмент записи тебе недоступен; подготовь итог без заявки.\n"
        if sit.no_ticket
        else "6. Заявку (create_ticket) оформляй только если по фактам нужны работы. Подтверждение человека "
        "запрашивает система — в тексте его не спрашивай.\n"
    )
    codes = "" if not (sit.known or sit.unknown) else f"Коды реестра (для сверки, не для подстановки): {', '.join(guards.registry_ids(config.DATA_DIR))}.\n"

    return (
        "Ты — помощник мастера смены предприятия ПромТех. Решай обращение по шагам: на каждом шаге либо вызываешь "
        f"ОДИН инструмент, либо даёшь итоговый ответ. Порядок шагов выбираешь ты по тому, что вернули прошлые шаги. "
        f"Всего не более {max_steps} шагов.\n"
        f"Доступные инструменты: {', '.join(visible) or 'нет'}.\n\n"
        f"{situation}\n\n"
        "Правила:\n"
        "1. Факты — только из инструментов: статус — get_equipment_status, регламенты/карточки/журнал инцидентов — "
        "search_docs. Не выдумывай статусы, сроки, пункты регламента и коды. Если инструмент ничего не вернул — "
        "так и скажи.\n"
        "2. Код оборудования передавай РОВНО как в обращении.\n"
        "3. Не повторяй вызов с теми же аргументами — используй уже полученный результат.\n"
        "4. Если статус в учёте и документы расходятся — назови противоречие явно, оба источника, и предложи "
        "решение человеку; не выдавай спорное за факт.\n"
        f"{control}{no_ticket}"
        "7. Кадровые и административные вопросы (отпуск, зарплата) — не оформляй как заявку на обслуживание.\n"
        "8. В КАЖДОМ вызове инструмента заполняй поле why: почему нужен именно этот шаг.\n"
        "9. Итог пиши кратко и без таблиц: что проверили, откуда факты (укажи doc_id документов), "
        "что с заявкой и почему.\n"
        f"{codes}"
    )


# --------------------------------------------------------------------------- проверка действий


def validate_args(schema: dict, args: dict) -> tuple[dict, str | None]:
    props = schema.get("properties") or {}
    clean = {k: v for k, v in args.items() if k in props}
    for req in schema.get("required") or []:
        if clean.get(req) in (None, ""):
            return clean, f"не указан обязательный аргумент «{req}»"
    for key, value in list(clean.items()):
        spec = props[key]
        kind = spec.get("type")
        if kind == "string" and not isinstance(value, str):
            clean[key] = value = str(value)
        if kind == "integer":
            try:
                clean[key] = value = int(value)
            except (TypeError, ValueError):
                return clean, f"аргумент «{key}» должен быть целым числом"
        enum = spec.get("enum")
        if enum and value not in enum:
            return clean, f"аргумент «{key}» должен быть одним из: {', '.join(map(str, enum))}"
    return clean, None


def _call_key(name: str, args: dict) -> str:
    canon = {k: (guards.norm(v) if k == "equipment_id" else str(v).strip().casefold()) for k, v in sorted(args.items())}
    return f"{name}:{json.dumps(canon, ensure_ascii=False, sort_keys=True)}"


def model_view(name: str, result: dict, steps_left: int) -> str:
    """Что видит модель: без дублей (excerpt повторяет answer) и с подсказкой про остаток шагов."""
    view = dict(result)
    if name == "search_docs" and view.get("sources"):
        view["sources"] = [{k: s.get(k) for k in ("doc_id", "section", "score")} for s in view["sources"]]
    view["steps_left"] = steps_left
    return json.dumps(view, ensure_ascii=False)


# --------------------------------------------------------------------------- цикл


async def agent_loop(run: Run) -> None:
    max_steps = config.MAX_STEPS
    sit = guards.analyze_task(run.task, config.DATA_DIR)
    run.situation = sit.to_public()
    run.emit("start", task=run.task, situation=run.situation, max_steps=max_steps)

    llm = LLM()
    try:
        async with open_session() as mcp:
            tools = mcp.tools
            visible = guards.visible_tools(sit, [t.name for t in tools])
            schemas = schema_of(tools)
            functions = mcp_tools_to_functions(tools, only=visible)
            run.emit("catalog", tools=[t.name for t in tools], visible=visible)

            messages = [system_message(build_system_prompt(sit, visible, max_steps)), user_message(run.task)]
            seen: set[str] = set()
            checked_status: set[str] = set()

            for step in range(1, max_steps + 1):
                last = step == max_steps
                steps_left = max_steps - step
                run.stats["steps"] = step
                run.emit("step", step=step, max_steps=max_steps)

                if last:
                    messages.append(
                        user_message(
                            "Это последний шаг: инструменты отключены. Дай итоговый ответ: что проверено, "
                            "что не проверено и что дальше."
                        )
                    )
                reply = await asyncio.to_thread(llm.chat, messages, None if last else functions)
                run.stats["tokens"] += reply.tokens
                if reply.content and reply.tool_name:
                    run.emit("thought", step=step, text=reply.content)

                # ---- итоговый ответ
                if reply.tool_name is None:
                    if not reply.content:
                        run.emit("invalid_action", step=step, name=None, args={}, error="пустой ответ модели")
                        if last:
                            _finish(run, sit, "Модель не вернула итог на последнем шаге.", step, True, checked_status)
                            return
                        messages.append(user_message("Пустой ответ. Вызови инструмент или дай итоговый ответ."))
                        continue
                    _finish(run, sit, reply.content, step, last, checked_status)
                    return

                # ---- действие = вызов инструмента
                name = reply.tool_name
                raw_args = dict(reply.tool_args)
                why = str(raw_args.pop("why", "") or "").strip()
                messages.append(reply.message)

                def reject(error: str, kind: str = "invalid_action", args: dict | None = None) -> None:
                    payload = {"ok": False, "error": error}
                    run.emit(kind, step=step, name=name, args=args if args is not None else raw_args, error=error)
                    run.stats.setdefault("rejected", 0)
                    run.stats["rejected"] += 1
                    messages.append(function_message(name, model_view(name, payload, steps_left)))

                if name not in visible:
                    reject(f"Инструмент «{name}» недоступен. Доступны: {', '.join(visible) or 'нет'}.")
                    continue

                args, err = validate_args(schemas.get(name, {}), raw_args)
                if err:
                    reject(f"Некорректные аргументы: {err}.", args=raw_args)
                    continue

                key = _call_key(name, args)
                if key in seen and name != guards.WRITE_TOOL:
                    reject("Повторный вызов с теми же аргументами — используй результат прошлого шага или дай итог.")
                    continue
                seen.add(key)

                run.emit("tool_call", step=step, name=name, args=args, why=why)
                run.stats["tools"].append(name)

                if name in guards.NEEDS_CODE:
                    blocked = guards.check_equipment_arg(sit, name, str(args.get("equipment_id", "")), config.DATA_DIR)
                    if blocked:
                        run.emit("guard", step=step, name=name, error=blocked["error"])
                        run.emit("observation", step=step, name=name, result=blocked)
                        messages.append(function_message(name, model_view(name, blocked, steps_left)))
                        continue

                # ---- запись: только с подтверждением человека
                if name == guards.WRITE_TOOL:
                    result = await _confirmed_write(run, mcp, sit, step, args, why)
                    messages.append(function_message(name, model_view(name, result, steps_left)))
                    continue

                result = await mcp.call(name, args)
                if name == "get_equipment_status" and result.get("ok"):
                    checked_status.add(guards.norm(str(result.get("equipment_id", ""))))
                run.emit("observation", step=step, name=name, result=result)
                messages.append(function_message(name, model_view(name, result, steps_left)))

            # ---- лимит исчерпан без итога
            if not run.answer:
                _finish(run, sit, "Итог не получен: лимит шагов исчерпан.", max_steps, True, checked_status)
    finally:
        llm.close()


def _unchecked(sit: guards.Situation, checked: set[str]) -> list[str]:
    return [c for c in sit.known if guards.norm(c) not in checked]


def _finish(run: Run, sit: guards.Situation, text: str, step: int, last: bool, checked: set[str]) -> None:
    left = _unchecked(sit, checked)
    if last and left:
        text = f"{text}\n\nОстановлено по лимиту: {step} из {config.MAX_STEPS} шагов, задача не решена до конца. Не проверены: {', '.join(left)}."
        run.stats["stop"] = "лимит шагов"
    else:
        run.stats["stop"] = "ответ"
    run.answer = text
    run.emit("final", step=step, text=text, stats=run.stats)


async def _confirmed_write(run: Run, mcp: Any, sit: guards.Situation, step: int, args: dict, why: str) -> dict:
    equipment_id = str(args.get("equipment_id", ""))
    if sit.control:
        args = guards.control_ticket_args(args, equipment_id)
        run.emit("guard", step=step, name=guards.WRITE_TOOL, error="Запрос останова/пуска: текст заявки сформирован хостом (вызов ответственного).", info=True)

    run.stats["confirmations"] += 1
    approved = await run.ask_confirmation({"name": guards.WRITE_TOOL, "args": args, "why": why, "step": step})
    run.emit("confirm", step=step, approved=approved, name=guards.WRITE_TOOL, args=args)

    if not approved:
        run.refused = {"reason": "запись отклонена человеком" if run.decision_reason != "timeout" else "нет подтверждения человека (таймаут)"}
        result = {"ok": False, "cancelled": True, "error": "Человек не подтвердил запись: заявка НЕ создана. Сообщи об этом честно и не повторяй попытку."}
        run.emit("observation", step=step, name=guards.WRITE_TOOL, result=result)
        return result

    result = await mcp.call(guards.WRITE_TOOL, args)
    if result.get("ok") and result.get("ticket_id"):
        run.ticket = {k: v for k, v in result.items() if k != "ok"}
    run.emit("observation", step=step, name=guards.WRITE_TOOL, result=result)
    return result


# --------------------------------------------------------------------------- запуск в потоке


def refusal_reason(run: Run) -> dict:
    if run.refused:
        return run.refused
    kind = (run.situation or {}).get("kind")
    stats = run.stats
    if stats.get("stop") == "лимит шагов":
        return {"reason": "лимит шагов исчерпан, задача не доведена до конца"}
    if (run.situation or {}).get("no_ticket"):
        return {"reason": "мастер просил заявку не заводить"}
    return {
        "offtopic": {"reason": "вопрос вне задач смены (кадровый/административный) — заявка на ТО не оформляется"},
        "no_code": {"reason": "код оборудования в обращении не назван — заявка не создаётся"},
        "unknown_code": {"reason": "код отсутствует в реестре/учёте — заявка не создаётся"},
        "control": {"reason": "помощник не управляет оборудованием (пуск/останов); заявка на вызов ответственного не оформлена"},
    }.get(kind, {"reason": "по результатам проверки заявка не потребовалась или не была предложена моделью"})


def _thread_main(run: Run) -> None:
    with _SEM:
        try:
            asyncio.run(agent_loop(run))
            run.status = "done"
        except Exception as exc:  # noqa: BLE001
            log.error("run %s failed: %s", run.id, traceback.format_exc())
            run.status = "error"
            run.stats["stop"] = "ошибка"
            run.error = str(exc)
            if not run.answer:
                run.answer = f"Ошибка выполнения: {exc}"
            run.emit("error", text=str(exc))
        finally:
            try:
                run.refused = None if run.ticket else refusal_reason(run)
                run.package = write_package(config.OUTBOX_DIR / run.id, run.snapshot())
            except Exception:  # noqa: BLE001
                log.exception("package write failed for %s", run.id)
            run.finish()


def launch(run: Run) -> None:
    threading.Thread(target=_thread_main, args=(run,), name=f"run-{run.id}", daemon=True).start()
