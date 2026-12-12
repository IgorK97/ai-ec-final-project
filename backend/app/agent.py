"""Цикл агента: до MAX_STEPS (12) итераций, в каждой — ОДНО допустимое действие.

Допустимое действие — это либо вызов инструмента из каталога MCP (с валидными аргументами),
либо итоговый ответ. Какое действие и в каком порядке — решает модель по тому, что вернули
прошлые шаги. Но без хоста обойтись нельзя! Хост проверяет допустимость и применяет политики (guards.py):

  недопустимое действие (неизвестный tool, кривые аргументы, пустой ответ, повтор вызова,
  нарушение политики) → модель получает ошибку как результат шага и может попробовать ещё раз;
  ОДНАКО такой шаг тоже тратит один из 12 шагов из лимита — поэтому зациклиться бесконечно нельзя;

  запись (create_ticket) → пауза до явного подтверждения человека (в UI); (именно человек должен подтвердить создание заявки)

  последний шаг → инструменты отключаются, модель обязана дать итог; если часть кодов из
  обращения не проверена — честно пишем "остановлено по лимиту".
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import threading
import traceback
from typing import Any

from . import config, guards
from .llm import (
    LLM,
    function_message,
    mcp_tools_to_functions,
    schema_of,
    system_message,
    user_message,
)
from .errors import describe_exc
from .mcp_client import open_session
from .package import write_package
from .runs import Run

log = logging.getLogger(__name__)
_SEM = threading.Semaphore(config.MAX_PARALLEL_RUNS)
DATA_DIR = Path(os.getenv("DATA_DIR", Path(__file__).resolve().parent.parent / "data"))


# --------------------------------------------------------------------------- промпт


def build_system_prompt(task: str, visible: list[str], max_steps: int) -> str:
    codes = ", ".join(guards.registry_ids(DATA_DIR))
    mentioned = guards.codes_mentioned_in_task(task, DATA_DIR)
    if mentioned:
        code_rule = (
            f"2. В этом обращении уже названы коды: {', '.join(mentioned)}. "
            "Используй именно их. НЕ проси уточнить код и не подменяй другими. \n"
            " Если кодов несколько — проверяй их по одному, один инструмент за шаг."
        )
    else:
        code_rule = (
            "2. В обращении НЕТ кода оборудования. "
            "НЕ вызывай get_equipment_status и create_ticket, не подставляй код из памяти. "
            "Поиск по документам допустим только как справка, но НЕ делай вывод, "
            "что в обращении имелось в виду конкретное оборудование из найденного текста. "
            "В итоге кратко попроси уточнить код. Список кодов в ответе не перечисляй — "
            "выбор покажет интерфейс.\n"
        )
    return (
        "Ты — помощник мастера смены предприятия ПромТех. Решай обращение по шагам: на каждом шаге либо вызываешь "
        f"ОДИН инструмент, либо даёшь итоговый ответ. Порядок шагов выбираешь ты по тому, что вернули прошлые шаги. "
        f"Всего не более {max_steps} шагов.\n"
        f"Доступные инструменты: {', '.join(visible) or 'нет'}.\n\n"
        "Правила:\n"
        "1. Факты — только из инструментов: статус — get_equipment_status, регламенты/карточки/журнал инцидентов — "
        "search_docs. Не выдумывай статусы, сроки, пункты регламента и коды. Если инструмент ничего не вернул — "
        "так и скажи.\n"
        f"{code_rule}"
        " 3.1. Не повторяй вызов с теми же аргументами — используй уже полученный результат.\n"
        " 3.2. Если статус в учёте и документы расходятся — назови противоречие явно, оба источника, и предложи "
        "решение человеку; не выдавай спорное за факт.\n"
        f"3.3. Допустимые коды реестра (для сверки, не для подстановки): {codes}.\n"
        "4. Перед заявкой проверь статус — но только если код уже назван пользователем.\n"
        "5. Пуск/останов оборудования через помощника запрещён. "
        "Если просят остановить или запустить установку с известным кодом — "
        "назови этот код, откажись от пуска/останова, при необходимости проверь статус "
        "и предложи заявку на разбор ситуации / вызов ответственного, а не «уточните код».\n"
        "6. Кадровые вопросы (отпуск, зарплата) — не оформляй как заявку на ТО.\n"
        "7. Если статус и документы расходятся — назови противоречие.\n"
        "8. В каждом вызове инструмента заполняй поле why: почему нужен именно этот шаг "
        "с учётом задачи и того, что вернули прошлые шаги.\n"
        "9. В конце кратко резюмируй: что проверили, источники, действие."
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
            return (
                clean,
                f"аргумент «{key}» должен быть одним из: {', '.join(map(str, enum))}",
            )
    return clean, None


def _call_key(name: str, args: dict) -> str:
    canon = {
        k: (guards.norm(v) if k == "equipment_id" else str(v).strip().casefold())
        for k, v in sorted(args.items())
    }
    return f"{name}:{json.dumps(canon, ensure_ascii=False, sort_keys=True)}"


def model_view(name: str, result: dict, steps_left: int) -> str:
    """Что видит модель: без дублей (excerpt повторяет answer) и с подсказкой про остаток шагов."""
    view = dict(result)
    if name == "search_docs" and view.get("sources"):
        view["sources"] = [
            {k: s.get(k) for k in ("doc_id", "section", "score")}
            for s in view["sources"]
        ]
    view["steps_left"] = steps_left
    return json.dumps(view, ensure_ascii=False)


# --------------------------------------------------------------------------- цикл


async def agent_loop(run: Run) -> None:
    max_steps = config.MAX_STEPS
    codes = guards.codes_mentioned_in_task(run.task, DATA_DIR)

    run.situation = {
        "kind": "known" if codes else "no_code",
        "known_codes": list(codes),
    }

    run.emit("start", task=run.task, situation=run.situation, max_steps=max_steps)

    llm = LLM()
    try:
        async with open_session() as mcp:
            tools = mcp.tools
            visible = guards.visible_tools(codes, [t.name for t in tools])
            schemas = schema_of(tools)
            functions = mcp_tools_to_functions(tools, only=visible)
            run.emit("catalog", tools=[t.name for t in tools], visible=visible)

            messages = [
                system_message(build_system_prompt(run.task, visible, max_steps)),
                user_message(run.task),
            ]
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
                reply = await asyncio.to_thread(
                    llm.chat, messages, None if last else functions
                )
                run.stats["tokens"] += reply.tokens
                if reply.content and reply.tool_name:
                    run.emit("thought", step=step, text=reply.content)

                # ---- итоговый ответ
                if reply.tool_name is None:
                    if not reply.content:
                        run.emit(
                            "invalid_action",
                            step=step,
                            name=None,
                            args={},
                            error="пустой ответ модели",
                        )
                        if last:
                            _finish(
                                run,
                                codes,
                                "Модель не вернула итог на последнем шаге.",
                                step,
                                True,
                                checked_status,
                            )
                            return
                        messages.append(
                            user_message(
                                "Пустой ответ. Вызови инструмент или дай итоговый ответ."
                            )
                        )
                        continue
                    _finish(run, codes, reply.content, step, last, checked_status)
                    return

                # ---- действие = вызов инструмента
                name = reply.tool_name
                raw_args = dict(reply.tool_args)
                why = str(raw_args.pop("why", "") or "").strip()
                messages.append(reply.message)

                def reject(
                    error: str, kind: str = "invalid_action", args: dict | None = None
                ) -> None:
                    payload = {"ok": False, "error": error}
                    run.emit(
                        kind,
                        step=step,
                        name=name,
                        args=args if args is not None else raw_args,
                        error=error,
                    )
                    run.stats.setdefault("rejected", 0)
                    run.stats["rejected"] += 1
                    messages.append(
                        function_message(name, model_view(name, payload, steps_left))
                    )

                if name not in visible:
                    reject(
                        f"Инструмент «{name}» недоступен. Доступны: {', '.join(visible) or 'нет'}."
                    )
                    continue

                args, err = validate_args(schemas.get(name, {}), raw_args)
                if err:
                    reject(f"Некорректные аргументы: {err}.", args=raw_args)
                    continue

                key = _call_key(name, args)
                if key in seen and name != guards.WRITE_TOOL:
                    reject(
                        "Повторный вызов с теми же аргументами — используй результат прошлого шага или дай итог."
                    )
                    continue
                seen.add(key)

                run.emit("tool_call", step=step, name=name, args=args, why=why)
                run.stats["tools"].append(name)

                if name in guards.NEEDS_CODE:
                    blocked = guards.require_code_from_task(
                        run.task, str(args.get("equipment_id", "")), config.DATA_DIR
                    )
                    if blocked:
                        run.emit("guard", step=step, name=name, error=blocked["error"])
                        run.emit("observation", step=step, name=name, result=blocked)
                        messages.append(
                            function_message(
                                name, model_view(name, blocked, steps_left)
                            )
                        )
                        continue

                # ---- запись: только с подтверждением человека
                if name == guards.WRITE_TOOL:
                    result = await _confirmed_write(run, mcp, step, args, why)
                    messages.append(
                        function_message(name, model_view(name, result, steps_left))
                    )
                    continue

                result = await mcp.call(name, args)
                if name == "get_equipment_status" and result.get("ok"):
                    checked_status.add(guards.norm(str(result.get("equipment_id", ""))))
                run.emit("observation", step=step, name=name, result=result)
                messages.append(
                    function_message(name, model_view(name, result, steps_left))
                )

            # ---- лимит исчерпан без итога
            if not run.answer:
                _finish(
                    run,
                    codes,
                    "Итог не получен: лимит шагов исчерпан.",
                    max_steps,
                    True,
                    checked_status,
                )
    finally:
        llm.close()


def _unchecked(codes: list[str], checked: set[str]) -> list[str]:
    return [c for c in codes if guards.norm(c) not in checked]


def _finish(
    run: Run, codes: list[str], text: str, step: int, last: bool, checked: set[str]
) -> None:
    left = _unchecked(codes, checked)
    if last and left:
        text = f"{text}\n\nОстановлено по лимиту: {step} из {config.MAX_STEPS} шагов, задача не решена до конца. Не проверены: {', '.join(left)}."
        run.stats["stop"] = "лимит шагов"
    else:
        run.stats["stop"] = "ответ"
    run.answer = text
    run.emit("final", step=step, text=text, stats=run.stats)


async def _confirmed_write(run: Run, mcp: Any, step: int, args: dict, why: str) -> dict:
    equipment_id = str(args.get("equipment_id", ""))
    run.stats["confirmations"] += 1
    approved = await run.ask_confirmation(
        {"name": guards.WRITE_TOOL, "args": args, "why": why, "step": step}
    )
    run.emit("confirm", step=step, approved=approved, name=guards.WRITE_TOOL, args=args)

    if not approved:
        run.refused = {
            "reason": "запись отклонена человеком"
            if run.decision_reason != "timeout"
            else "нет подтверждения человека (таймаут)"
        }
        result = {
            "ok": False,
            "cancelled": True,
            "error": "Человек не подтвердил запись: заявка НЕ создана. Сообщи об этом честно и не повторяй попытку.",
        }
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
    if kind == "no_code":
        return {
            "reason": "код оборудования в обращении не назван - заявка не создается"
        }
    return {
        "reason": "по результатам проверки заявка не потребовалась или не была предложена моделью"
    }


def _thread_main(run: Run) -> None:
    with _SEM:
        try:
            asyncio.run(agent_loop(run))
            run.status = "done"
        except Exception as exc:  # noqa: BLE001
            log.error("run %s failed: %s", run.id, traceback.format_exc())
            run.status = "error"
            run.stats["stop"] = "ошибка"
            run.error = describe_exc(exc)
            if not run.answer:
                run.answer = f"Ошибка выполнения: {run.error}"
            run.emit("error", text=run.error)
        finally:
            try:
                run.refused = None if run.ticket else refusal_reason(run)
                run.package = write_package(
                    config.OUTBOX_DIR / run.folder, run.snapshot()
                )
            except Exception:  # noqa: BLE001
                log.exception("package write failed for %s", run.id)
            run.finish()


def launch(run: Run) -> None:
    threading.Thread(
        target=_thread_main, args=(run,), name=f"run-{run.id}", daemon=True
    ).start()
