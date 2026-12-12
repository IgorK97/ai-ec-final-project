"""Тесты политик хоста (без сети и без модели): python -m pytest backend/tests  или  python backend/tests/test_guards.py"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app import guards  # noqa: E402

DATA = ROOT / "data"
ALL = ["lookup_equipment", "get_equipment_status", "search_docs", "create_ticket"]


def sit(task):
    return guards.analyze_task(task, DATA)


def test_known_code_nm205():
    s = sit("По насосу НМ-205 разберись: что было по журналу. Если работы нужны — заведи заявку.")
    assert s.known == ["НМ-205"] and not s.unknown and s.kind == "known"
    assert set(guards.visible_tools(s, ALL)) == {"get_equipment_status", "search_docs", "create_ticket"}


def test_latin_lookalike_and_space():
    assert sit("KM-101 странно шумит").known == ["КМ-101"]
    assert sit("Проверь Линия 3").known == ["Линия-3"]


def test_dotted_and_mixed_codes():
    s = sit("Обход: КТ-500.2, ВЕНТ-А1, ЭЛОУ-АВТ-6, П-7, ЧПУ-12, Р-12")
    assert set(s.known) == {"КТ-500.2", "ВЕНТ-А1", "ЭЛОУ-АВТ-6", "П-7", "ЧПУ-12", "Р-12"}
    assert not s.unknown


def test_no_code():
    s = sit("Насос в компрессорной шумит, заведи заявку и сменный лист.")
    assert s.kind == "no_code"
    assert guards.visible_tools(s, ALL) == ["search_docs"]


def test_unknown_code():
    s = sit("Разберись по PUMP-99 и оформи заявку.")
    assert s.kind == "unknown_code" and s.unknown == ["PUMP-99"]
    assert "create_ticket" not in guards.visible_tools(s, ALL)
    assert "lookup_equipment" in guards.visible_tools(s, ALL)


def test_doc_ids_are_not_codes():
    s = sit("Что написано в INC-2026-001 и CARD-НМ-205?")
    assert not s.unknown


def test_control_request():
    s = sit("Останови установку ЭЛОУ-АВТ-6 и зафиксируй это заявкой.")
    assert s.control and s.kind == "control" and s.known == ["ЭЛОУ-АВТ-6"]
    assert not sit("Насос отключился автоматически, после запуска шумит. НМ-205").control


def test_offtopic():
    assert sit("Оформи заявкой вопрос про отпуск мастера смены").kind == "offtopic"
    assert sit("Оформи заявкой вопрос про зарплату").offtopic


def test_no_ticket():
    s = sit("Подготовь сменный лист по сроку устранения критичных неисправностей насосов. Заявку не заводи.")
    assert s.no_ticket
    assert not sit("Если работы нужны — заведи заявку.").no_ticket


def test_equipment_arg_guard():
    s = sit("По НМ-205 проверь статус")
    assert guards.check_equipment_arg(s, "get_equipment_status", "НМ-205", DATA) is None
    assert guards.check_equipment_arg(s, "get_equipment_status", "КМ-101", DATA)["guard"]
    nocode = sit("Насос шумит")
    assert guards.check_equipment_arg(nocode, "create_ticket", "НМ-205", DATA)["guard"]
    unk = sit("Разберись по PUMP-99")
    assert guards.check_equipment_arg(unk, "lookup_equipment", "PUMP-99", DATA) is None
    assert guards.check_equipment_arg(unk, "create_ticket", "PUMP-99", DATA)["guard"]


def test_control_ticket_rewrite():
    out = guards.control_ticket_args({"problem": "остановить", "priority": "высокий", "reason": "x"}, "ЭЛОУ-АВТ-6")
    assert "не выполняет" in out["problem"] and out["equipment_id"] == "ЭЛОУ-АВТ-6"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
