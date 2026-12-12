"""Конфигурация backend из переменных окружения (см. .env.example)."""

from __future__ import annotations

import os
from pathlib import Path

try:  # локальный запуск без Docker: подхватываем .env из корня репозитория
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
except Exception:  # noqa: BLE001
    pass


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    return default if raw is None else raw.strip().lower() in {"1", "true", "yes", "on"}


ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.getenv("DATA_DIR", ROOT / "data"))
OUTBOX_DIR = Path(os.getenv("OUTBOX_DIR", ROOT / "outbox"))
SCENARIOS_FILE = Path(os.getenv("SCENARIOS_FILE", DATA_DIR / "scenarios.json"))

MCP_URL = os.getenv("MCP_URL", "http://mcp:8001/mcp")

# Цикл: до MAX_STEPS итераций, в каждой — одно допустимое действие
# (вызов инструмента из каталога MCP либо итоговый ответ).
MAX_STEPS = int(os.getenv("MAX_STEPS", "12"))
CONFIRM_TIMEOUT_SEC = int(os.getenv("CONFIRM_TIMEOUT_SEC", "600"))
MAX_PARALLEL_RUNS = int(os.getenv("MAX_PARALLEL_RUNS", "3"))

GIGACHAT_CREDENTIALS = os.getenv("GIGACHAT_CREDENTIALS", "").strip().strip("\"'")
GIGACHAT_SCOPE = os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS")
GIGACHAT_MODEL = os.getenv("GIGACHAT_MODEL", "GigaChat-2")
GIGACHAT_VERIFY_SSL = _bool("GIGACHAT_VERIFY_SSL", False)  # корпоративные/российские сертификаты
GIGACHAT_TIMEOUT = float(os.getenv("GIGACHAT_TIMEOUT", "60"))
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.0"))
LLM_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "700"))
LLM_RETRIES = int(os.getenv("LLM_RETRIES", "2"))
