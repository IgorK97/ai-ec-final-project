"""Пакет результата на диске: outbox/<ГГГГ-ММ-ДД_ЧЧ-ММ-СС>_<run_id>/{ticket.json, shift_note.md, trace.json}.

Сменный лист собирается хостом из того, что РЕАЛЬНО вернули инструменты (статус, документы,
номер заявки), а не из слов модели: итог модели вынесен в отдельный раздел.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

PACKAGE_FILES = ("shift_note.md", "ticket.json", "trace.json")


def _short(value: Any, limit: int = 140) -> str:
    text = (
        json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    )
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def collect_facts(events: list[dict]) -> dict:
    """Факты из наблюдений: статусы, источники документов, расхождения, пошаговая таблица."""
    statuses: list[dict] = []
    sources: dict[str, dict] = {}
    conflicts: list[str] = []
    steps: list[dict] = []
    calls: dict[int, dict] = {}

    for ev in events:
        kind = ev.get("kind")
        if kind == "tool_call":
            row = {
                "step": ev.get("step"),
                "tool": ev.get("name"),
                "why": ev.get("why") or "",
                "args": ev.get("args") or {},
                "outcome": "—",
            }
            calls[ev.get("step")] = row
            steps.append(row)
        elif kind == "invalid_action":
            steps.append(
                {
                    "step": ev.get("step"),
                    "tool": ev.get("name") or "—",
                    "why": "",
                    "args": ev.get("args") or {},
                    "outcome": f"отклонено: {ev.get('error', '')}",
                }
            )
        elif kind == "guard":
            row = calls.get(ev.get("step"))
            if row:
                row["outcome"] = (
                    f"заблокировано хостом: {_short(ev.get('error', ''), 110)}"
                )
        elif kind == "confirm":
            row = calls.get(ev.get("step"))
            if row:
                row["outcome"] = (
                    "человек подтвердил запись"
                    if ev.get("approved")
                    else "человек отклонил запись"
                )
        elif kind == "observation":
            res = ev.get("result") if isinstance(ev.get("result"), dict) else {}
            row = calls.get(ev.get("step"))
            name = ev.get("name")
            if name == "get_equipment_status" and res.get("ok"):
                statuses.append(res)
                if res.get("conflict_with_docs"):
                    conflicts.append(
                        f"{res.get('equipment_id')}: {res['conflict_with_docs']}"
                    )
                if row:
                    row["outcome"] = f"{res.get('equipment_id')}: «{res.get('status')}»"
            elif name == "search_docs":
                for s in res.get("sources") or []:
                    if s.get("doc_id"):
                        prev = sources.get(s["doc_id"])
                        if prev is None or (s.get("score") or 0) > (
                            prev.get("score") or 0
                        ):
                            sources[s["doc_id"]] = {
                                "doc_id": s["doc_id"],
                                "title": s.get("title", ""),
                                "section": s.get("section", ""),
                                "score": s.get("score"),
                            }
                if row:
                    row["outcome"] = (
                        f"фрагментов: {len(res.get('sources') or [])}"
                        if res.get("sources")
                        else (
                            res.get("note") or res.get("error") or "ничего не найдено"
                        )
                    )
            elif name == "create_ticket":
                if row:
                    row["outcome"] = (
                        res.get("ticket_id")
                        and f"создана {res['ticket_id']}"
                        or (res.get("error") or "заявка не создана")
                    )
            elif row and (res.get("error") or res.get("note")):
                row["outcome"] = _short(res.get("error") or res.get("note"), 110)
            elif row and name == "lookup_equipment":
                row["outcome"] = (
                    f"в реестре: {res.get('equipment_id')}"
                    if res.get("ok")
                    else (res.get("error") or "не найдено")
                )
    return {
        "statuses": statuses,
        "sources": list(sources.values()),
        "conflicts": conflicts,
        "steps": steps,
    }


def build_shift_note(run: dict, facts: dict, ticket_payload: dict) -> str:
    stats = run.get("stats") or {}
    sit = run.get("situation") or {}
    lines = [
        "# Сменный лист",
        "",
        f"**Обращение:** {run['task']}",
        f"**Прогон:** `{run['id']}` · {run.get('created_at', '')}",
        "",
        "## Итог",
        "",
        run.get("answer") or "—",
        "",
    ]
    # if sit.get("control_request"):
    #     lines += [
    #         "> ⚠️ В обращении есть просьба остановить/запустить оборудование. Помощник смены управление "
    #         "оборудованием не выполняет и инструкций по останову/пуску не выдаёт; допустима только заявка "
    #         "для вызова ответственного.",
    #         "",
    #     ]
    lines += ["## Факты из инструментов", ""]
    if facts["statuses"]:
        for st in facts["statuses"]:
            lines.append(
                f"- **Статус {st.get('equipment_id')}** (оперативный учёт): «{st.get('status')}», "
                f"{st.get('location') or '—'}, последнее ТО {st.get('last_service') or '—'}."
                + (f" Примечание: {st['note']}" if st.get("note") else "")
            )
    if facts["sources"]:
        for s in facts["sources"]:
            lines.append(
                f"- **Документ `{s['doc_id']}`** — {s.get('title') or ''} ({s.get('section') or 'раздел не указан'}), релевантность {s.get('score')}"
            )
    if not facts["statuses"] and not facts["sources"]:
        lines.append(
            "- Фактов из инструментов нет (ничего не найдено или инструменты не вызывались)."
        )
    lines.append("")

    if facts["conflicts"]:
        lines += ["## ⚠️ Расхождения источников", ""]
        lines += [f"- {c}" for c in facts["conflicts"]]
        lines += [
            "",
            "Решение по такому оборудованию принимает человек: данные учёта и документов не совпадают.",
            "",
        ]

    lines += [
        "## Ход работы",
        "",
        "| Шаг | Инструмент | Зачем (по словам модели) | Результат |",
        "|---|---|---|---|",
    ]
    for row in facts["steps"]:
        lines.append(
            f"| {row.get('step')} | `{row.get('tool')}` | {_short(row.get('why') or '—', 90)} | {_short(row.get('outcome') or '—', 90)} |"
        )
    if not facts["steps"]:
        lines.append("| — | — | — | инструменты не вызывались |")
    lines += ["", "## Заявка", ""]
    if ticket_payload.get("created"):
        lines.append(
            f"- Создана **{ticket_payload.get('ticket_id')}** на {ticket_payload.get('equipment_id')}, приоритет «{ticket_payload.get('priority')}»."
        )
        lines.append(f"- Описание: {ticket_payload.get('problem')}")
        lines.append(f"- Основание: {ticket_payload.get('reason')}")
    else:
        lines.append(
            f"- Не создана. Причина: {ticket_payload.get('refusal', {}).get('reason', '—')}"
        )
    lines += [
        "",
        "## Служебное",
        "",
        f"- Шагов цикла: {stats.get('steps', 0)} из {stats.get('max_steps', '—')}; остановка: {stats.get('stop') or '—'}",
        f"- Подтверждений записи запрошено: {stats.get('confirmations', 0)}",
        f"- Токенов: {stats.get('tokens', 0)}",
        f"- Тип обращения (по правилам хоста): {sit.get('kind', '—')}",
        "",
    ]
    return "\n".join(lines)


def write_package(outbox_dir: Path, run: dict) -> dict[str, Any]:
    outbox_dir.mkdir(parents=True, exist_ok=True)
    events = run.get("events") or []
    ticket = run.get("ticket")
    refused = run.get("refused")

    if ticket:
        ticket_payload = {"created": True, **ticket}
    else:
        ticket_payload = {
            "created": False,
            "refusal": refused or {"reason": "заявка не создавалась"},
        }
    (outbox_dir / "ticket.json").write_text(
        json.dumps(ticket_payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    facts = collect_facts(events)
    note = build_shift_note(run, facts, ticket_payload)
    (outbox_dir / "shift_note.md").write_text(note, encoding="utf-8")

    trace = {
        "run_id": run["id"],
        "folder": run.get("folder"),
        "task": run["task"],
        "created_at": run.get("created_at"),
        "status": run.get("status"),
        "situation": run.get("situation"),
        "stats": run.get("stats"),
        "ticket_created": bool(ticket),
        "answer": run.get("answer"),
        "events": events,
    }
    (outbox_dir / "trace.json").write_text(
        json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    return {
        "dir": str(outbox_dir),
        "files": list(PACKAGE_FILES),
        "ticket": ticket_payload,
        "facts": {
            "sources": facts["sources"],
            "conflicts": facts["conflicts"],
            "steps": facts["steps"],
        },
    }
