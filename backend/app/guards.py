"""Политики хоста: что модели можно и чего нельзя, независимо от того, что она «захочет».

Промпт — это просьба, код — это гарантия. Здесь всё, что должно выполняться жёстко:

* код оборудования берётся ТОЛЬКО из обращения (модель не подставляет «похожий»);
* без известного кода инструменты статуса и записи вообще не показываются модели;
* неизвестный код → только проверка в реестре/учёте, заявка недоступна;
* просьба остановить/запустить → управлять оборудованием нельзя, допустима лишь заявка
  «вызов ответственного», текст которой хост формирует сам;
* кадровые вопросы → заявка на ТО недоступна;
* «заявку не заводи» → запись недоступна.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

# инструменты для чтения: поиск по документации, проверка оборудования и получение его статуса
READ_TOOLS = {"lookup_equipment", "get_equipment_status", "search_docs"}
# создание заявки
WRITE_TOOL = "create_ticket"
# точный код оборудования нужен почти везде, кроме обычного поиска по документации
NEEDS_CODE = {"lookup_equipment", "get_equipment_status", "create_ticket"}


# def _norm(value: str) -> str:
#     lat_to_cyr = str.maketrans("ABCEHKMOPTXYabcehkmoptxy", "АВСЕНКМОРТХУавсенкмортху")
#     return value.strip().replace(" ", "-").translate(lat_to_cyr).casefold()


def codes_mentioned_in_task(task: str, data_dir: Path) -> list[str]:
    """Какие коды из реестра явно встречаются в тексте обращения."""
    task_n = norm(task)
    found = []
    for key, canonical in load_registry(data_dir).items():
        if key in task_n:
            found.append(canonical)
    return found


def norm(value: str) -> str:
    """Нормализация кода: пробелы → дефис, латиница-двойники → кириллица, регистр."""
    lat_to_cyr = str.maketrans("ABCEHKMOPTXYabcehkmoptxy", "АВСЕНКМОРТХУавсенкмортху")
    return (value or "").strip().replace(" ", "-").translate(lat_to_cyr).casefold()


def load_registry(data_dir: Path) -> dict[str, str]:
    raw = json.loads((data_dir / "equipment_registry.json").read_text(encoding="utf-8"))
    return {norm(item["id"]): item["id"] for item in raw["equipment"]}


def registry_ids(data_dir: Path) -> list[str]:
    return list(load_registry(data_dir).values())


def visible_tools(codes: list[str], all_tools: list[str]) -> list[str]:
    allowed = (
        {"get_equipment_status", "search_docs", WRITE_TOOL}
        if codes
        else {"search_docs"}
    )
    return [t for t in all_tools if t in allowed]


def require_code_from_task(task: str, equipment_id: str, data_dir: Path) -> dict | None:
    """Если код не назван в обращении — ошибка для tool (модель не должна угадывать)."""
    mentioned = codes_mentioned_in_task(task, data_dir)
    if not mentioned:
        return {
            "error": (
                "В обращении нет кода оборудования из реестра. "
                "Нельзя подставлять код самостоятельно. "
                "Попроси человека назвать код оборудования и не вызывай инструменты с выдуманным id."
            ),
            "blocked_code": equipment_id,
        }
    key = _norm(equipment_id)
    registry = load_registry(data_dir)
    canonical = registry.get(key)
    if canonical is None:
        return {
            "error": (
                f"Код «{equipment_id}» не из реестра и не был назван в обращении. "
                f"В обращении упомянуто: {', '.join(mentioned)}. Не угадывай другие коды."
            ),
            "blocked_code": equipment_id,
        }
    if canonical not in mentioned:
        return {
            "error": (
                f"Код «{canonical}» не встречался в тексте обращения. "
                f"Разрешены только названные: {', '.join(mentioned)}. Не подставляй похожие коды."
            ),
            "blocked_code": equipment_id,
        }
    return None
