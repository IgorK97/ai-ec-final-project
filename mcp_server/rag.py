"""RAG-слой MCP-сервера: нарезка корпуса, индекс в Qdrant, семантический поиск.

Основа — корпусный код из эталонного бэкенда (та же multilingual MiniLM через
fastembed/ONNX, что в Модуле 4). Отличия от эталона:

* индекс версионируется отпечатком корпуса (fingerprint): изменили data/corpus —
  при следующем старте автоматически строится новая коллекция, алиас переключается;
* ничего не пишем в data/ (каталог смонтирован read-only);
* имена коллекции/алиаса свои, чтобы не конфликтовать с другими проектами в том же Qdrant.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
import uuid
from pathlib import Path

from fastembed import TextEmbedding
from qdrant_client import QdrantClient
from qdrant_client.models import (
    CreateAlias,
    CreateAliasOperation,
    DeleteAlias,
    DeleteAliasOperation,
    Distance,
    PayloadSchemaType,
    PointStruct,
    VectorParams,
)

log = logging.getLogger("rag")

MODEL_NAME = os.getenv(
    "EMBEDDING_MODEL",
    # В fastembed нужно ПОЛНОЕ имя модели, с префиксом sentence-transformers/.
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
)
QDRANT_URL = os.getenv("QDRANT_URL", "http://qdrant:6333")
ALIAS = os.getenv("QDRANT_ALIAS", "ai_ec_final")
COLLECTION_PREFIX = os.getenv("QDRANT_COLLECTION_PREFIX", "ai_ec_final_chunks")
KEEP_COLLECTIONS = 2
CHUNK_SIZE = 600
OVERLAP = 150
TOP_K = 3
MIN_SCORE = float(os.getenv("MIN_SCORE", "0.25"))
NAMESPACE = uuid.UUID("6f8a9c2e-3d51-4b7a-9f10-2c4d6e8b0a13")

_lock = threading.Lock()
_model: TextEmbedding | None = None
_client: QdrantClient | None = None
_ready = False


# --------------------------------------------------------------------------- нарезка


def chunk_text(text: str, size: int, overlap: int) -> list[str]:
    if overlap >= size:
        raise ValueError("overlap должен быть меньше size, иначе шаг окна будет нулевым")
    step = size - overlap
    chunks: list[str] = []
    start = 0
    while start < len(text):
        piece = text[start : start + size]
        if piece.strip():
            chunks.append(piece)
        start += step
    return chunks


def _load_records(data_dir: Path) -> list[dict]:
    items: list[dict] = []
    for path in sorted((data_dir / "corpus").glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc_id = doc.get("doc_id", path.stem)
        for record_no, rec in enumerate(doc.get("records", [])):
            text = (rec.get("text") or "").strip()
            if not text:
                continue
            items.append(
                {
                    "doc_id": doc_id,
                    "type": doc.get("type") or "",
                    "title": doc.get("title", doc_id),
                    "equipment": doc.get("equipment") or [],
                    "version": doc.get("version") or "",
                    "date": doc.get("date") or "",
                    "page": rec.get("page"),
                    "section": rec.get("section") or "",
                    "record_no": record_no,
                    "text": text,
                }
            )
    return items


def _chunk_id(record: dict, chunk_no: int) -> str:
    key = f"{record['doc_id']}|{record.get('record_no')}|{record.get('page')}|{record.get('section')}|{chunk_no}"
    return str(uuid.uuid5(NAMESPACE, key))


def _build_chunks(records: list[dict]) -> list[dict]:
    chunks: list[dict] = []
    for record in records:
        for chunk_no, piece in enumerate(chunk_text(record["text"], CHUNK_SIZE, OVERLAP)):
            chunks.append(
                {
                    "id": _chunk_id(record, chunk_no),
                    "payload": {
                        "doc_id": record["doc_id"],
                        "type": record["type"],
                        "title": record["title"],
                        "equipment": record["equipment"],
                        "version": record["version"],
                        "date": record["date"],
                        "page": record["page"],
                        "section": record["section"],
                        "chunk_no": chunk_no,
                        "text": piece,
                    },
                }
            )
    return chunks


def corpus_fingerprint(data_dir: Path) -> str:
    h = hashlib.sha256()
    h.update(MODEL_NAME.encode("utf-8"))
    for path in sorted((data_dir / "corpus").glob("*.json")):
        h.update(path.name.encode("utf-8"))
        h.update(path.read_bytes())
    return h.hexdigest()[:12]


# --------------------------------------------------------------------------- модель и Qdrant


def _get_model() -> TextEmbedding:
    global _model
    if _model is None:
        log.info("Loading embedding model %s", MODEL_NAME)
        _model = TextEmbedding(model_name=MODEL_NAME)
    return _model


def _embed(texts: list[str]) -> list[list[float]]:
    return [vec.tolist() for vec in _get_model().embed(texts)]


def _get_client() -> QdrantClient:
    global _client
    if _client is None:
        _client = QdrantClient(url=QDRANT_URL)
    return _client


def _alias_target(client: QdrantClient) -> str | None:
    try:
        for a in client.get_aliases().aliases:
            if a.alias_name == ALIAS:
                return a.collection_name
    except Exception:  # noqa: BLE001
        pass
    return None


def _switch_alias(client: QdrantClient, collection: str) -> None:
    ops = []
    if _alias_target(client):
        ops.append(DeleteAliasOperation(delete_alias=DeleteAlias(alias_name=ALIAS)))
    ops.append(CreateAliasOperation(create_alias=CreateAlias(collection_name=collection, alias_name=ALIAS)))
    client.update_collection_aliases(change_aliases_operations=ops)


def _drop_old_collections(client: QdrantClient, keep: int) -> None:
    ours = sorted(
        (c.name for c in client.get_collections().collections if c.name.startswith(COLLECTION_PREFIX)),
    )
    current = _alias_target(client)
    for name in ours[:-keep]:
        if name != current:
            client.delete_collection(name)


def _build_index(client: QdrantClient, data_dir: Path, collection: str) -> int:
    records = _load_records(data_dir)
    chunks = _build_chunks(records)
    if not chunks:
        raise RuntimeError("нарезка не дала ни одного чанка: проверьте data/corpus")
    log.info("Indexing corpus: %s records -> %s chunks", len(records), len(chunks))
    vectors = _embed([c["payload"]["text"] for c in chunks])

    if client.collection_exists(collection):
        client.delete_collection(collection)
    client.create_collection(
        collection_name=collection,
        vectors_config=VectorParams(size=len(vectors[0]), distance=Distance.COSINE),
    )
    for field in ("type", "doc_id", "equipment"):
        client.create_payload_index(collection_name=collection, field_name=field, field_schema=PayloadSchemaType.KEYWORD)
    client.upsert(
        collection_name=collection,
        points=[PointStruct(id=c["id"], vector=v, payload=c["payload"]) for c, v in zip(chunks, vectors)],
        wait=True,
    )
    return len(chunks)


def ensure_index(data_dir: Path) -> dict:
    """Гарантирует актуальный индекс. Возвращает краткий отчёт для логов/health."""
    global _ready
    with _lock:
        client = _get_client()
        for attempt in range(40):
            try:
                client.get_collections()
                break
            except Exception as exc:  # noqa: BLE001
                if attempt == 39:
                    raise RuntimeError(f"Qdrant недоступен: {QDRANT_URL}") from exc
                time.sleep(2)

        fp = corpus_fingerprint(data_dir)
        collection = f"{COLLECTION_PREFIX}_{fp}"
        report = {"collection": collection, "fingerprint": fp, "model": MODEL_NAME}

        if _alias_target(client) == collection and client.collection_exists(collection):
            _get_model()
            report["action"] = "reuse"
        else:
            if not client.collection_exists(collection):
                report["chunks"] = _build_index(client, data_dir, collection)
                report["action"] = "built"
            else:
                _get_model()
                report["action"] = "alias-only"
            _switch_alias(client, collection)
            _drop_old_collections(client, KEEP_COLLECTIONS)
        _ready = True
        return report


# --------------------------------------------------------------------------- поиск


def _clean_excerpt(text: str, max_len: int = 720) -> str:
    lines: list[str] = []
    for raw in text.splitlines():
        line = re.sub(r"^#+\s*", "", raw.strip())
        line = re.sub(r"\*\*([^*]+)\*\*", r"\1", line)
        line = re.sub(r"^[-*]\s+", "• ", line).strip()
        if not line or line == "---":
            continue
        lines.append(line)
    body = "\n".join(lines)
    if len(body) <= max_len:
        return body
    cut = body[: max_len + 1]
    for sep in ("\n", ". ", "; ", " "):
        pos = cut.rfind(sep)
        if pos > max_len // 2:
            end = pos + (1 if sep.startswith((".", ";")) else 0)
            return body[:end].rstrip(" ,;:") + "…"
    return body[:max_len].rstrip(" ,;:") + "…"


def search(question: str, data_dir: Path, top_k: int = TOP_K) -> dict:
    """Dense-retrieval по Qdrant. Если релевантного нет — так и говорим, без выдумок."""
    q = (question or "").strip()
    if not q:
        return {"ok": False, "error": "пустой запрос", "answer": "", "sources": []}

    if not _ready:
        ensure_index(data_dir)
    vector = _embed([q])[0]
    hits = _get_client().query_points(collection_name=ALIAS, query=vector, limit=max(1, min(top_k, 8))).points

    filtered = [h for h in hits if (h.score or 0) >= MIN_SCORE]
    if not filtered:
        return {"ok": True, "answer": "", "sources": [], "note": "В корпусе нет релевантных фрагментов"}

    snippets: list[str] = []
    sources: list[dict] = []
    for h in filtered:
        p = h.payload or {}
        excerpt = _clean_excerpt(str(p.get("text") or ""))
        snippets.append(f"[{p.get('doc_id', '')}] {excerpt}")
        sources.append(
            {
                "doc_id": p.get("doc_id", ""),
                "title": p.get("title", ""),
                "section": p.get("section") or "",
                "excerpt": excerpt,
                "score": round(float(h.score or 0), 4),
            }
        )
    return {
        "ok": True,
        "answer": "\n\n".join(snippets),
        "sources": sources,
        "note": f"семантический поиск · найдено фрагментов: {len(sources)}",
    }
