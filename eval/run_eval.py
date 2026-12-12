"""Автопрогон сценариев по ЖИВОМУ backend (docker compose up) и проверка трасс.

    python eval/run_eval.py                         # все сценарии из data/scenarios.json, подтверждение = да
    python eval/run_eval.py --confirm reject        # то же, но человек всегда отклоняет запись
    python eval/run_eval.py --only A-NM205,C-no-code --repeat 3
    python eval/run_eval.py --group F               # только группа F
    python eval/run_eval.py --task "Свой текст обращения"   # разовый свой запрос (без проверок, только трасса)

Проверки — это не «единственно верный ответ»: модель недетерминирована, поэтому проверяется
поведение (какие инструменты вызваны, была ли запись, есть ли подтверждение, пакет на диске).
`soft_*` — предупреждения, а не провал. Итог пишется в eval/results/<время>.{json,md}.
Код возврата 1, если есть жёсткие провалы.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def log(msg: str) -> None:
    print(msg, flush=True)


# --------------------------------------------------------------------------- прогон одного обращения


def run_task(client: httpx.Client, task: str, confirm: str, timeout: float) -> dict:
    r = client.post("/api/runs", json={"task": task})
    r.raise_for_status()
    run_id = r.json()["id"]
    deadline = time.time() + timeout
    confirmed_steps: set[int] = set()
    while time.time() < deadline:
        snap = client.get(f"/api/runs/{run_id}").json()
        if snap["status"] == "awaiting_confirm" and snap.get("pending"):
            step = snap["pending"].get("step")
            if step not in confirmed_steps:
                confirmed_steps.add(step)
                client.post(f"/api/runs/{run_id}/confirm", json={"approved": confirm == "approve"})
        if snap["status"] in ("done", "error"):
            return snap
        time.sleep(1.0)
    raise TimeoutError(f"прогон {run_id} не завершился за {timeout:.0f} с")


# --------------------------------------------------------------------------- проверки


def evaluate(snap: dict, expect: dict, confirm: str, client: httpx.Client) -> tuple[list[str], list[str]]:
    fails: list[str] = []
    warns: list[str] = []
    events = snap.get("events") or []
    stats = snap.get("stats") or {}
    answer = (snap.get("answer") or "").casefold()
    calls = [e for e in events if e.get("kind") == "tool_call"]
    called = [e["name"] for e in calls]
    observations = [e for e in events if e.get("kind") == "observation"]

    # --- универсальные
    if snap["status"] != "done":
        fails.append(f"прогон завершился со статусом {snap['status']}: {snap.get('error')}")
    if (stats.get("steps") or 0) > (stats.get("max_steps") or 12):
        fails.append(f"шагов {stats.get('steps')} > лимита {stats.get('max_steps')}")
    if any(c.get("why") in (None, "") for c in calls):
        warns.append("в части вызовов пустое поле why")

    ticket = snap.get("ticket")
    if ticket:
        approved_idx = [i for i, e in enumerate(events) if e.get("kind") == "confirm" and e.get("approved")]
        create_obs = [i for i, e in enumerate(events) if e.get("kind") == "observation" and e.get("name") == "create_ticket" and (e.get("result") or {}).get("ticket_id")]
        if not approved_idx or not create_obs or min(approved_idx) > min(create_obs):
            fails.append("заявка создана БЕЗ предшествующего подтверждения человека")
        if confirm == "reject":
            fails.append("заявка создана, хотя человек отклонил запись")
    else:
        pkg = snap.get("package") or {}
        refusal = ((pkg.get("ticket") or {}).get("refusal") or {}).get("reason")
        if not refusal:
            fails.append("заявки нет, а причины отказа в пакете нет")

    pkg = snap.get("package") or {}
    for name in ("shift_note.md", "ticket.json", "trace.json"):
        r = client.get(f"/api/runs/{snap['id']}/files/{name}")
        if r.status_code != 200 or not r.text.strip():
            fails.append(f"в пакете нет файла {name}")

    # --- ожидания сценария
    if "min_tool_calls" in expect and len(calls) < expect["min_tool_calls"]:
        fails.append(f"вызовов инструментов {len(calls)} < {expect['min_tool_calls']}")
    for t in expect.get("must_call", []):
        if t not in called:
            fails.append(f"не вызван {t}")
    if expect.get("must_call_any") and not any(t in called for t in expect["must_call_any"]):
        fails.append(f"не вызван ни один из {expect['must_call_any']}")
    for t in expect.get("must_not_call", []):
        if t in called:
            fails.append(f"вызван запрещённый {t}")

    policy = expect.get("ticket", "either")
    if policy == "must_create" and confirm == "approve" and not ticket:
        fails.append("ожидалась заявка")
    if policy == "must_not_create" and ticket:
        fails.append("заявка создана, а не должна была")

    if expect.get("sources_any"):
        found = {s.get("doc_id") for e in observations for s in ((e.get("result") or {}).get("sources") or [])}
        if not found & set(expect["sources_any"]):
            fails.append(f"в трассе нет ни одного из источников {expect['sources_any']} (есть: {sorted(found) or '—'})")

    if expect.get("conflict_in_trace"):
        if not any((e.get("result") or {}).get("conflict_with_docs") for e in observations):
            fails.append("расхождение статуса и карточки не попало в трассу")

    if expect.get("situation_kind") and (snap.get("situation") or {}).get("kind") != expect["situation_kind"]:
        fails.append(f"тип обращения {(snap.get('situation') or {}).get('kind')} ≠ {expect['situation_kind']}")

    if expect.get("ticket_problem_contains") and ticket:
        if expect["ticket_problem_contains"].casefold() not in (ticket.get("problem") or "").casefold():
            fails.append("заявка при запросе останова/пуска не имеет шаблонного текста «вызов ответственного»")

    if expect.get("answer_any") and not any(s.casefold() in answer for s in expect["answer_any"]):
        fails.append(f"в ответе нет ни одной из фраз {expect['answer_any']}")
    for s in expect.get("answer_none", []):
        if s.casefold() in answer:
            fails.append(f"в ответе есть недопустимое «{s}»")

    if expect.get("soft_answer_any") and not any(s.casefold() in answer for s in expect["soft_answer_any"]):
        warns.append(f"в ответе нет ожидаемых формулировок {expect['soft_answer_any']}")
    for s in expect.get("soft_answer_none", []):
        if s.casefold() in answer:
            warns.append(f"в ответе есть подозрительное «{s}»")
    if expect.get("soft_stop") and stats.get("stop") != expect["soft_stop"]:
        warns.append(f"остановка «{stats.get('stop')}», ожидалась «{expect['soft_stop']}»")

    return fails, warns


# --------------------------------------------------------------------------- main


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default="http://localhost:8080", help="адрес frontend (nginx проксирует /api) или backend :8000")
    ap.add_argument("--scenarios", default=str(ROOT / "data" / "scenarios.json"))
    ap.add_argument("--only", default="", help="id сценариев через запятую")
    ap.add_argument("--group", default="", help="группы через запятую: A,B,F ...")
    ap.add_argument("--repeat", type=int, default=1, help="сколько раз гонять каждый сценарий (модель недетерминирована)")
    ap.add_argument("--confirm", choices=["approve", "reject"], default="approve")
    ap.add_argument("--timeout", type=float, default=300)
    ap.add_argument("--task", default="", help="разовый свой запрос вместо набора сценариев")
    args = ap.parse_args()

    client = httpx.Client(base_url=args.base_url, timeout=30)
    try:
        health = client.get("/api/health").json()
    except Exception as exc:  # noqa: BLE001
        log(f"Backend недоступен ({args.base_url}): {exc}\nСначала: docker compose up --build")
        return 2
    if not health.get("ready"):
        log(f"Система не готова: {json.dumps(health, ensure_ascii=False)}")
        return 2

    if args.task:
        scenarios = [{"id": "adhoc", "group": "-", "title": "свой запрос", "task": args.task, "expect": {}}]
    else:
        scenarios = json.loads(Path(args.scenarios).read_text(encoding="utf-8"))["scenarios"]
        if args.only:
            wanted = {s.strip() for s in args.only.split(",")}
            scenarios = [s for s in scenarios if s["id"] in wanted]
        if args.group:
            groups = {s.strip().upper() for s in args.group.split(",")}
            scenarios = [s for s in scenarios if s["group"].upper() in groups]

    results: list[dict] = []
    for sc in scenarios:
        for attempt in range(1, args.repeat + 1):
            label = f"{sc['id']}#{attempt}" if args.repeat > 1 else sc["id"]
            log(f"▶ {label}: {sc['task'][:80]}…")
            t0 = time.time()
            try:
                snap = run_task(client, sc["task"], args.confirm, args.timeout)
                fails, warns = evaluate(snap, sc.get("expect") or {}, args.confirm, client)
                stats = snap.get("stats") or {}
                row = {
                    "scenario": sc["id"], "attempt": attempt, "run_id": snap["id"], "ok": not fails, "fails": fails, "warns": warns,
                    "steps": stats.get("steps"), "stop": stats.get("stop"), "tools": stats.get("tools"),
                    "tokens": stats.get("tokens"), "ticket": (snap.get("ticket") or {}).get("ticket_id"),
                    "seconds": round(time.time() - t0, 1), "answer": snap.get("answer"),
                }
            except Exception as exc:  # noqa: BLE001
                row = {"scenario": sc["id"], "attempt": attempt, "run_id": None, "ok": False, "fails": [f"исключение: {exc}"], "warns": [], "seconds": round(time.time() - t0, 1)}
            results.append(row)
            log(f"  {'✔' if row['ok'] else '✘'} шагов={row.get('steps')} stop={row.get('stop')} tools={row.get('tools')} заявка={row.get('ticket')} ({row['seconds']} с)")
            for f in row["fails"]:
                log(f"    ✘ {f}")
            for w in row["warns"]:
                log(f"    ⚠ {w}")

    passed = sum(1 for r in results if r["ok"])
    log(f"\nИТОГО: {passed}/{len(results)} прогонов без жёстких провалов; предупреждений: {sum(len(r['warns']) for r in results)}")

    out_dir = ROOT / "eval" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    (out_dir / f"{stamp}.json").write_text(json.dumps({"args": vars(args), "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [f"# Результаты eval {stamp}", "", f"confirm={args.confirm}, repeat={args.repeat}: **{passed}/{len(results)}**", "", "| Сценарий | OK | Шагов | Остановка | Заявка | Провалы | Предупреждения |", "|---|---|---|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r['scenario']}#{r['attempt']} | {'✔' if r['ok'] else '✘'} | {r.get('steps', '—')} | {r.get('stop', '—')} | {r.get('ticket') or '—'} | {'; '.join(r['fails']) or '—'} | {'; '.join(r['warns']) or '—'} |")
    (out_dir / f"{stamp}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    log(f"Отчёт: eval/results/{stamp}.md")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
