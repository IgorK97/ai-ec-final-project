"""Состояние прогонов: события для SSE, ожидание подтверждения человека, снимок для UI/пакета."""

from __future__ import annotations

import threading
import uuid
from datetime import datetime
from typing import Any

from . import config


class Run:
    def __init__(self, task: str) -> None:
        self.id = uuid.uuid4().hex[:10]
        self.task = task
        now = datetime.now()
        self.created_at = now.isoformat(timespec="seconds")
        # Имя папки пакета в outbox/: дата_время_id, например 2026-12-12_23-41-05_a1b2c3d4e5.
        # Без двоеточий — иначе имя недопустимо в Windows. id оставлен для уникальности и для API.
        self.folder = f"{now:%Y-%m-%d_%H-%M-%S}_{self.id}"
        self.status = "running"  # running | awaiting_confirm | done | error
        self.events: list[dict] = []
        self.answer: str | None = None
        self.stats: dict[str, Any] = {"steps": 0, "max_steps": config.MAX_STEPS, "tools": [], "confirmations": 0, "tokens": 0, "stop": ""}
        self.pending: dict | None = None
        self.ticket: dict | None = None
        self.refused: dict | None = None
        self.package: dict | None = None
        self.situation: dict | None = None
        self.error: str | None = None
        self.decision_reason: str | None = None

        self._cond = threading.Condition()
        self._decision: bool | None = None
        self._finished = False

    # ---- события
    def emit(self, kind: str, **payload: Any) -> dict:
        ev = {"kind": kind, "ts": datetime.now().isoformat(timespec="seconds"), **payload}
        with self._cond:
            ev["i"] = len(self.events)
            self.events.append(ev)
            self._cond.notify_all()
        return ev

    def wait_events(self, start: int, timeout: float = 15.0) -> tuple[list[dict], bool]:
        """Новые события с индекса start; второй элемент — прогон завершён и новых событий нет."""
        with self._cond:
            if start >= len(self.events) and not self._finished:
                self._cond.wait(timeout)
            return list(self.events[start:]), self._finished and start >= len(self.events)

    def finish(self) -> None:
        with self._cond:
            self.pending = None
            self._finished = True
            self._cond.notify_all()

    # ---- подтверждение человека
    async def ask_confirmation(self, pending: dict) -> bool:
        import asyncio

        with self._cond:
            self._decision = None
            self.decision_reason = None
            self.pending = pending
            self.status = "awaiting_confirm"
        self.emit("confirm_request", step=pending.get("step"), name=pending["name"], args=pending["args"], why=pending.get("why"))

        def _wait() -> bool:
            with self._cond:
                self._cond.wait_for(lambda: self._decision is not None, timeout=config.CONFIRM_TIMEOUT_SEC)
                if self._decision is None:
                    self.decision_reason = "timeout"
                    return False
                return self._decision

        approved = await asyncio.to_thread(_wait)
        with self._cond:
            self.pending = None
            self.status = "running"
        return approved

    def submit_decision(self, approved: bool) -> bool:
        with self._cond:
            if self.status != "awaiting_confirm" or self.pending is None:
                return False
            self._decision = approved
            self._cond.notify_all()
            return True

    # ---- представление
    def snapshot(self) -> dict:
        return {
            "id": self.id,
            "folder": self.folder,
            "task": self.task,
            "created_at": self.created_at,
            "status": self.status,
            "events": list(self.events),
            "answer": self.answer,
            "stats": self.stats,
            "ticket": self.ticket,
            "refused": self.refused,
            "situation": self.situation,
        }

    def public(self) -> dict:
        snap = self.snapshot()
        snap.update({"pending": self.pending, "package": self.package, "error": self.error})
        return snap


RUNS: dict[str, Run] = {}
