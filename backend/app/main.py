"""ПромТех — помощник смены: HTTP API (хост агента).

POST /api/runs                   запустить прогон (возвращает id сразу, цикл идёт в фоне)
GET  /api/runs/{id}/stream       SSE: события цикла в реальном времени (id события = индекс, поддерживается Last-Event-ID)
POST /api/runs/{id}/confirm      подтвердить/отклонить запись заявки
GET  /api/runs/{id}              снимок прогона
GET  /api/runs                   история (с диска: переживает перезапуск)
GET  /api/runs/{id}/files/{name} файл пакета: shift_note.md | ticket.json | trace.json
GET  /api/examples               сценарии из data/scenarios.json (кнопки в UI и eval — один источник)
GET  /api/health                 готовность: ключ модели, доступность MCP
"""

from __future__ import annotations

import asyncio
import json
import logging
import re

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import config
from .agent import launch
from .errors import describe_exc
from .mcp_client import open_session
from .package import PACKAGE_FILES
from .runs import RUNS, Run

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("api")

app = FastAPI(title="ПромТех — помощник смены", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

RUN_ID_RE = re.compile(r"^[0-9a-f]{10}$")
# папка пакета: 2026-12-12_23-41-05_<id>; старые папки без даты (просто <id>) тоже читаются
FOLDER_RE = re.compile(r"^(?:\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}_)?([0-9a-f]{10})$")


def _run_dir(run_id: str):
    """Папка пакета по id прогона (или None)."""
    if not RUN_ID_RE.match(run_id):
        return None
    run = RUNS.get(run_id)
    if run and (config.OUTBOX_DIR / run.folder).is_dir():
        return config.OUTBOX_DIR / run.folder
    if config.OUTBOX_DIR.exists():
        for d in config.OUTBOX_DIR.iterdir():
            m = FOLDER_RE.match(d.name)
            if d.is_dir() and m and m.group(1) == run_id:
                return d
    return None


class StartRequest(BaseModel):
    task: str = Field(min_length=3, max_length=4000)


class ConfirmRequest(BaseModel):
    approved: bool


def _get_run(run_id: str) -> Run:
    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(404, "прогон не найден (возможно, сервис перезапускался) — см. историю на диске")
    return run


# --------------------------------------------------------------------------- служебное


async def _ping_mcp() -> dict:
    try:
        async with asyncio.timeout(6):
            async with open_session() as mcp:
                return {"ok": True, "tools": [t.name for t in mcp.tools]}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": describe_exc(exc, 300)}


@app.get("/api/health")
def health():
    mcp = asyncio.run(_ping_mcp())
    return {
        "ok": True,
        "model_key": bool(config.GIGACHAT_CREDENTIALS),
        "mcp": mcp,
        "max_steps": config.MAX_STEPS,
        "ready": bool(config.GIGACHAT_CREDENTIALS) and mcp["ok"],
    }


@app.get("/api/examples")
def examples():
    try:
        raw = json.loads(config.SCENARIOS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"examples": []}
    keep = ("id", "group", "title", "description", "task", "kind")
    return {"examples": [{k: s.get(k) for k in keep} for s in raw.get("scenarios", [])]}


# --------------------------------------------------------------------------- прогоны


@app.post("/api/runs")
def start_run(body: StartRequest):
    if not config.GIGACHAT_CREDENTIALS:
        raise HTTPException(503, "Не задан GIGACHAT_CREDENTIALS (см. .env.example)")
    run = Run(body.task.strip())
    RUNS[run.id] = run
    launch(run)
    return {"id": run.id, "status": run.status}


@app.get("/api/runs/{run_id}/stream")
def stream(run_id: str, request: Request, start: int = 0):
    run = _get_run(run_id)
    last = request.headers.get("last-event-id", "")
    idx = int(last) + 1 if last.isdigit() else start

    def gen():
        nonlocal idx
        yield "retry: 3000\n\n"
        while True:
            events, done = run.wait_events(idx, timeout=15.0)
            for ev in events:
                yield f"id: {ev['i']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
                idx = ev["i"] + 1
            if done:
                yield f"event: end\ndata: {json.dumps({'status': run.status})}\n\n"
                return
            if not events:
                yield ": keep-alive\n\n"

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@app.post("/api/runs/{run_id}/confirm")
def confirm(run_id: str, body: ConfirmRequest):
    run = _get_run(run_id)
    if not run.submit_decision(body.approved):
        raise HTTPException(409, "Подтверждение сейчас не требуется")
    return {"ok": True, "approved": body.approved}


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    return _get_run(run_id).public()


@app.get("/api/runs")
def history(limit: int = 40):
    items: dict[str, dict] = {}
    if config.OUTBOX_DIR.exists():
        for d in config.OUTBOX_DIR.iterdir():
            trace = d / "trace.json"
            m = FOLDER_RE.match(d.name)
            if d.is_dir() and m and trace.exists():
                try:
                    t = json.loads(trace.read_text(encoding="utf-8"))
                except Exception:  # noqa: BLE001
                    continue
                items[m.group(1)] = {
                    "id": m.group(1),
                    "folder": d.name,
                    "task": t.get("task"),
                    "created_at": t.get("created_at"),
                    "status": t.get("status"),
                    "ticket_created": t.get("ticket_created"),
                    "stop": (t.get("stats") or {}).get("stop"),
                    "steps": (t.get("stats") or {}).get("steps"),
                    "kind": (t.get("situation") or {}).get("kind"),
                }
    for run in RUNS.values():  # идущие сейчас — ещё не на диске
        if run.id not in items:
            items[run.id] = {
                "id": run.id,
                "folder": run.folder,
                "task": run.task,
                "created_at": run.created_at,
                "status": run.status,
                "ticket_created": bool(run.ticket),
                "stop": run.stats.get("stop"),
                "steps": run.stats.get("steps"),
                "kind": (run.situation or {}).get("kind"),
            }
    ordered = sorted(items.values(), key=lambda x: x.get("created_at") or "", reverse=True)
    return {"runs": ordered[: max(1, min(limit, 200))]}


@app.get("/api/runs/{run_id}/files/{name}")
def package_file(run_id: str, name: str, download: bool = False):
    run_dir = _run_dir(run_id)
    if run_dir is None or name not in PACKAGE_FILES:
        raise HTTPException(404, "нет такого файла")
    path = run_dir / name
    if not path.exists():
        raise HTTPException(404, "пакет ещё не записан")
    headers = {"Content-Disposition": f'attachment; filename="{run_id}-{name}"'} if download else {}
    media = "application/json" if name.endswith(".json") else "text/markdown"
    return PlainTextResponse(path.read_text(encoding="utf-8"), media_type=f"{media}; charset=utf-8", headers=headers)
