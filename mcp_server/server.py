"""MCP-сервер ПромТеха: отдельный контур систем (учёт, реестр, поиск по корпусу, запись заявок).

Хост (backend) ничего не знает о том, как устроены данные, — он видит только каталог tools
и вызывает их по протоколу MCP (streamable HTTP). Модель не имеет прямого доступа ни к файлам,
ни к Qdrant.

Tools:
  lookup_equipment      — чтение: есть ли код в реестре (идемпотентно)
  get_equipment_status  — чтение: статус из оперативного учёта (идемпотентно)
  search_docs           — чтение: семантический поиск по корпусу (RAG, Qdrant)
  create_ticket         — ЗАПИСЬ: создаёт заявку. Подтверждение человека обеспечивает хост (backend);
                          сервер дополнительно валидирует реестр и приоритет.

Каждый вызов пишется в журнал аудита outbox/mcp_audit.jsonl.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

import rag

DATA_DIR = Path(os.getenv("DATA_DIR", "/app/data"))
OUTBOX_DIR = Path(os.getenv("OUTBOX_DIR", "/app/outbox"))
HOST = os.getenv("MCP_HOST", "0.0.0.0")
PORT = int(os.getenv("MCP_PORT", "8001"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s", stream=sys.stderr)
log = logging.getLogger("mcp_server")

Priority = Literal["низкий", "средний", "высокий", "критический"]

app = MCPServer(
    "promtech-ops",
    instructions=(
        "Системы учёта ПромТеха: реестр и статус оборудования, поиск по регламентам/карточкам/журналу "
        "инцидентов, создание заявок на обслуживание."
    ),
)

_write_lock = threading.Lock()


# --------------------------------------------------------------------------- данные


def _norm(value: str) -> str:
    """Нормализация кода: пробелы → дефис, латиница-двойники → кириллица, регистр.

    (Дублирует backend/app/guards.py::norm — это два разных контура, общего пакета нет намеренно.)
    """
    lat_to_cyr = str.maketrans("ABCEHKMOPTXYabcehkmoptxy", "АВСЕНКМОРТХУавсенкмортху")
    return (value or "").strip().replace(" ", "-").translate(lat_to_cyr).casefold()


def _registry() -> dict[str, dict]:
    raw = json.loads((DATA_DIR / "equipment_registry.json").read_text(encoding="utf-8"))
    return {_norm(item["id"]): item for item in raw["equipment"]}


def _statuses() -> dict[str, dict]:
    raw = json.loads((DATA_DIR / "equipment_status.json").read_text(encoding="utf-8"))
    return {_norm(item["id"]): item for item in raw["equipment"]}


def _audit(tool: str, args: dict, result: dict) -> None:
    try:
        OUTBOX_DIR.mkdir(parents=True, exist_ok=True)
        entry = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "tool": tool,
            "args": args,
            "ok": bool(result.get("ok")),
            "error": result.get("error"),
        }
        with (OUTBOX_DIR / "mcp_audit.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 — аудит не должен ронять инструмент
        log.exception("audit write failed")


# --------------------------------------------------------------------------- tools


@app.tool()
def lookup_equipment(equipment_id: str) -> dict:
    """Проверка кода оборудования по реестру (НСИ). Только чтение.

    Args:
        equipment_id: Код оборудования ровно в том виде, как его назвал пользователь.
    """
    item = _registry().get(_norm(equipment_id))
    if item is None:
        result = {
            "ok": False,
            "found": False,
            "error": f"Оборудование «{equipment_id}» не найдено в реестре",
        }
    else:
        result = {"ok": True, "found": True, "equipment_id": item["id"], "name": item.get("name", "")}
    _audit("lookup_equipment", {"equipment_id": equipment_id}, result)
    return result


@app.tool()
def get_equipment_status(equipment_id: str) -> dict:
    """Текущий статус оборудования из оперативного учёта. Только чтение.

    Args:
        equipment_id: Код оборудования из реестра.
    """
    registry, statuses = _registry(), _statuses()
    key = _norm(equipment_id)
    if key not in registry:
        result = {"ok": False, "error": f"Оборудование «{equipment_id}» не найдено в реестре"}
    else:
        canonical = registry[key]["id"]
        row = statuses.get(key)
        if not row:
            result = {"ok": False, "equipment_id": canonical, "error": f"В оперативном учёте нет статуса для {canonical}"}
        else:
            result = {
                "ok": True,
                "equipment_id": canonical,
                "name": registry[key].get("name", ""),
                "status": row.get("status"),
                "location": row.get("location"),
                "last_service": row.get("last_service"),
                "note": row.get("note") or "",
                "conflict_with_docs": row.get("conflict_with_docs") or "",
                "source": "оперативный учёт (equipment_status.json)",
            }
    _audit("get_equipment_status", {"equipment_id": equipment_id}, result)
    return result


@app.tool()
def search_docs(question: str, top_k: int = 3) -> dict:
    """Семантический поиск (RAG) по регламентам, карточкам оборудования и журналу инцидентов.

    Args:
        question: Вопрос обычным языком, например «срок устранения критичных неисправностей насосов».
        top_k: Сколько фрагментов вернуть (1–8).
    """
    try:
        result = rag.search(question, DATA_DIR, top_k=top_k)
    except Exception as exc:  # noqa: BLE001
        log.exception("search failed")
        result = {"ok": False, "error": f"Поиск недоступен: {exc}", "answer": "", "sources": []}
    _audit("search_docs", {"question": question, "top_k": top_k}, result)
    return result


@app.tool()
def create_ticket(equipment_id: str, problem: str, priority: Priority, reason: str) -> dict:
    """Создать заявку на обслуживание (ЗАПИСЬ в учёт). Хост вызывает только после подтверждения человека.

    Args:
        equipment_id: Код оборудования из реестра.
        problem: Описание проблемы.
        priority: низкий | средний | высокий | критический.
        reason: Основание — какие факты из инструментов привели к заявке.
    """
    args = {"equipment_id": equipment_id, "priority": priority}
    item = _registry().get(_norm(equipment_id))
    if item is None:
        result = {"ok": False, "error": f"Нельзя создать заявку: код «{equipment_id}» отсутствует в реестре"}
    elif not (problem or "").strip() or not (reason or "").strip():
        result = {"ok": False, "error": "Нельзя создать заявку: пустые поля problem/reason"}
    else:
        OUTBOX_DIR.mkdir(parents=True, exist_ok=True)
        tickets_file = OUTBOX_DIR / "tickets.jsonl"
        lock_file = OUTBOX_DIR / ".tickets.lock"
        with _write_lock, lock_file.open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)  # и между процессами, и между потоками
            count = 0
            if tickets_file.exists():
                count = sum(1 for line in tickets_file.read_text(encoding="utf-8").splitlines() if line.strip())
            ticket = {
                "ticket_id": f"TKT-2026-{count + 1:03d}",
                "equipment_id": item["id"],
                "problem": problem.strip(),
                "priority": priority,
                "reason": reason.strip(),
                "status": "created",
                "created_at": datetime.now().isoformat(timespec="seconds"),
            }
            with tickets_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(ticket, ensure_ascii=False) + "\n")
            fcntl.flock(lock, fcntl.LOCK_UN)
        result = {"ok": True, **ticket}
    _audit("create_ticket", args, result)
    return result


# --------------------------------------------------------------------------- запуск


def main() -> None:
    try:
        report = rag.ensure_index(DATA_DIR)
        log.info("RAG index: %s", report)
    except Exception:  # noqa: BLE001
        # Сервер всё равно поднимется: поиск повторит попытку и вернёт ok:false, а не уронит цикл агента.
        log.exception("Не удалось подготовить индекс при старте — повторим при первом поиске")

    # Сервер доступен только во внутренней сети compose (порт наружу не публикуется),
    # поэтому защиту от DNS-rebinding по Host-заголовку отключаем: хост обращается как http://mcp:8001.
    app.run(
        "streamable-http",
        host=HOST,
        port=PORT,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )


if __name__ == "__main__":
    main()
