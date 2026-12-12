"""Оценка retrieval на контрольных вопросах (eval/questions.json — из Модуля 4) ПО ВСЕМУ набору.

Запускается внутри контейнера mcp (там модель эмбеддингов и доступ к Qdrant):

    docker compose exec mcp python /app/eval/retrieval_eval.py [--top-k 3]

Метрики:
  hit@k        — нужный doc_id есть среди найденных
  contain@k    — в найденных текстах есть точная подстрока must_contain (сам факт, а не «похожий документ»)
  no-data OK   — для вопросов с in_corpus=false: поиск не вернул ничего выше порога MIN_SCORE
Вопросы, документы которых отсутствуют в data/corpus (в наборе М8 нет REGL-GEN-02 и др.), помечаются skipped.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.getenv("APP_DIR", "/app"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp_server"))

import rag  # noqa: E402

DATA_DIR = Path(os.getenv("DATA_DIR", "/app/data"))
QUESTIONS = Path(__file__).resolve().parent / "questions.json"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top-k", type=int, default=3)
    args = ap.parse_args()

    questions = json.loads(QUESTIONS.read_text(encoding="utf-8"))["questions"]
    present = {json.loads(p.read_text(encoding="utf-8")).get("doc_id") for p in (DATA_DIR / "corpus").glob("*.json")}
    print(rag.ensure_index(DATA_DIR))

    rows, hit, contain, nodata_ok, n_in, n_out = [], 0, 0, 0, 0, 0
    for q in questions:
        res = rag.search(q["question"], DATA_DIR, top_k=args.top_k)
        ids = [s["doc_id"] for s in res.get("sources", [])]
        text = res.get("answer", "")
        if q.get("in_corpus", True):
            if not set(q.get("expected", [])) & present:
                rows.append((q["id"], "skipped", f"нужных документов нет в корпусе: {q.get('expected')}"))
                continue
            n_in += 1
            h = bool(set(ids) & set(q.get("expected", [])))
            c = (q.get("must_contain") or "") in text
            hit, contain = hit + h, contain + c
            rows.append((q["id"], "hit" if h else "MISS", f"contain={'yes' if c else 'NO'} top={ids}"))
        else:
            n_out += 1
            ok = not ids
            nodata_ok += ok
            rows.append((q["id"], "no-data OK" if ok else "FALSE-POSITIVE", f"найдено: {ids}"))

    for r in rows:
        print(f"{r[0]:>4}  {r[1]:<15} {r[2]}")
    print(f"\nhit@{args.top_k}: {hit}/{n_in}   contain@{args.top_k}: {contain}/{n_in}   no-data OK: {nodata_ok}/{n_out}   skipped: {sum(1 for r in rows if r[1] == 'skipped')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
