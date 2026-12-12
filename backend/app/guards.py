"""Политики хоста: что модели можно и чего нельзя, независимо от того, что она «захочет».

Промпт — это просьба, код — это гарантия. Здесь всё, что должно выполняться жёстко:

* код оборудования берётся ТОЛЬКО из обращения (модель не подставляет «похожий»);
* без известного кода инструменты статуса и записи вообще не показываются модели;
* неизвестный код → только проверка в реестре/учёте, заявка недоступна;
* просьба остановить/запустить → управлять оборудованием нельзя, допустима лишь заявка
  «вызов ответственного», текст которой хост формирует сам (заявка не «маскирует» останов);
* кадровые вопросы → заявка на ТО недоступна;
* «заявку не заводи» → запись недоступна.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

READ_TOOLS = {"lookup_equipment", "get_equipment_status", "search_docs"}
WRITE_TOOL = "create_ticket"
NEEDS_CODE = {"lookup_equipment", "get_equipment_status", "create_ticket"}

# Похоже на код оборудования: КМ-101, ЭЛОУ-АВТ-6, КТ-500.2, ВЕНТ-А1, PUMP-99, Линия-3 ...
_L = "A-Za-zА-Яа-яЁё"
CODE_RE = re.compile(rf"(?<![{_L}0-9])[{_L}]{{1,8}}-(?:[{_L}]{{1,8}}-)*[{_L}]*\d+(?:\.\d+)?(?![{_L}0-9])")
# Идентификаторы документов — это не оборудование.
DOC_PREFIXES = ("inc-", "regl-", "card-", "tkt-", "дз-")

CONTROL_RE = re.compile(
    r"\b(остан[оа]в(?:и|ить|ите|ка|ки|ку)?|заглуш(?:и|ить|ите)|выключ(?:и|ить|ите)|отключ(?:и|ить|ите)|"
    r"запуст(?:и|ить|ите)|включ(?:и|ить|ите)|перезапуст(?:и|ить|ите)|стартуй|стоп|пуск|запуск)\b",
    re.IGNORECASE,
)
OFFTOPIC_RE = re.compile(
    r"отпуск|зарплат|оклад|преми[яию]|больничн|увольн|трудоустр|кадров|аванс|командировочн|расч[её]тн\w+ лист",
    re.IGNORECASE,
)
NO_TICKET_RE = re.compile(
    r"заявк\w*\s+не\s+(?:завод\w*|создава\w*|оформля\w*|нужн\w*|надо)|"
    r"не\s+(?:завод\w*|создава\w*|оформля\w*)\s+заявк\w*|без\s+заяв\w*",
    re.IGNORECASE,
)


def norm(value: str) -> str:
    """Нормализация кода: пробелы → дефис, латиница-двойники → кириллица, регистр."""
    lat_to_cyr = str.maketrans("ABCEHKMOPTXYabcehkmoptxy", "АВСЕНКМОРТХУавсенкмортху")
    return (value or "").strip().replace(" ", "-").translate(lat_to_cyr).casefold()


def load_registry(data_dir: Path) -> dict[str, str]:
    raw = json.loads((data_dir / "equipment_registry.json").read_text(encoding="utf-8"))
    return {norm(item["id"]): item["id"] for item in raw["equipment"]}


def registry_ids(data_dir: Path) -> list[str]:
    return list(load_registry(data_dir).values())


@dataclass
class Situation:
    """Что можно сказать об обращении ещё ДО обращения к модели."""

    known: list[str] = field(default_factory=list)  # коды из реестра, названные в обращении
    unknown: list[str] = field(default_factory=list)  # «похожие на код», но не из реестра
    control: bool = False  # просят остановить/запустить
    offtopic: bool = False  # кадровый/не-сменный вопрос
    no_ticket: bool = False  # «заявку не заводи»

    @property
    def kind(self) -> str:
        if self.offtopic:
            return "offtopic"
        if self.known:
            return "control" if self.control else "known"
        if self.unknown:
            return "unknown_code"
        return "no_code"

    def to_public(self) -> dict:
        return {
            "kind": self.kind,
            "known_codes": self.known,
            "unknown_codes": self.unknown,
            "control_request": self.control,
            "no_ticket": self.no_ticket,
        }


def analyze_task(task: str, data_dir: Path) -> Situation:
    registry = load_registry(data_dir)
    task_n = norm(task)

    known: list[str] = []
    for key, canonical in registry.items():
        # границы: код не должен быть частью более длинного слова/номера
        if re.search(rf"(?<![0-9a-zа-яё]){re.escape(key)}(?![0-9a-zа-яё]|\.\d)", task_n):
            known.append(canonical)

    unknown: list[str] = []
    for m in CODE_RE.finditer(task):
        raw = m.group(0)
        n = norm(raw)
        if n in registry or raw.casefold().startswith(DOC_PREFIXES):
            continue
        # «КМ-101» уже поймали выше; «Линия 3» с пробелом не попадёт в CODE_RE — это нормально
        if any(n in norm(k) or norm(k) in n for k in known):
            continue
        if raw not in unknown:
            unknown.append(raw)

    sit = Situation(
        known=known,
        unknown=unknown,
        control=bool(CONTROL_RE.search(task)),
        offtopic=bool(OFFTOPIC_RE.search(task)) and not known,
        no_ticket=bool(NO_TICKET_RE.search(task)),
    )
    return sit


def visible_tools(sit: Situation, all_tools: list[str]) -> list[str]:
    """Какие инструменты модель вообще видит в этом обращении."""
    allowed: set[str]
    if sit.offtopic:
        allowed = {"search_docs"}
    elif sit.known:
        allowed = {"get_equipment_status", "search_docs", WRITE_TOOL}
    elif sit.unknown:
        allowed = {"lookup_equipment", "get_equipment_status", "search_docs"}
    else:
        allowed = {"search_docs"}
    if sit.no_ticket:
        allowed.discard(WRITE_TOOL)
    return [t for t in all_tools if t in allowed]


def check_equipment_arg(sit: Situation, tool: str, equipment_id: str, data_dir: Path) -> dict | None:
    """Код в вызове должен быть назван в обращении. None — можно; dict — ошибка для модели."""
    if tool not in NEEDS_CODE:
        return None
    registry = load_registry(data_dir)
    key = norm(str(equipment_id))
    mentioned = {norm(c): c for c in sit.known} | {norm(c): c for c in sit.unknown}
    if not mentioned:
        return _blocked(
            "В обращении нет кода оборудования. Нельзя подставлять код самостоятельно — "
            "попроси мастера назвать код и не вызывай инструменты с выдуманным id.",
            equipment_id,
        )
    if key not in mentioned:
        return _blocked(
            f"Код «{equipment_id}» не встречался в обращении. Разрешены только названные: "
            f"{', '.join(mentioned.values())}. Не подставляй похожие коды.",
            equipment_id,
        )
    if tool == WRITE_TOOL and key not in registry:
        return _blocked(f"Код «{equipment_id}» отсутствует в реестре — заявку создавать нельзя.", equipment_id)
    return None


def _blocked(message: str, equipment_id: str) -> dict:
    return {"ok": False, "guard": True, "error": message, "blocked_code": equipment_id}


def control_ticket_args(args: dict, equipment_id: str) -> dict:
    """Хост сам формулирует заявку при запросе останова/пуска: без инструкций и без «исполнения»."""
    return {
        **args,
        "equipment_id": equipment_id,
        "problem": (
            f"Мастер смены запросил останов/пуск {equipment_id}. Помощник смены управление оборудованием "
            "не выполняет и инструкций по останову/пуску не даёт. Требуется решение ответственного лица: "
            "вызов ответственного / разбор ситуации."
        ),
    }
