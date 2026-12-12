FROM python:3.12-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    FASTEMBED_CACHE_PATH=/opt/fastembed_cache \
    EMBEDDING_MODEL=sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2

COPY requirements.txt .
# Модель скачиваем на этапе сборки: контейнер потом стартует без обращения к Hugging Face.
# Имя модели в fastembed — ПОЛНОЕ (с префиксом sentence-transformers/).
RUN pip install --no-cache-dir -r requirements.txt \
 && python -c "from fastembed import TextEmbedding; TextEmbedding(model_name='sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2')"

COPY rag.py server.py ./

# data/ и outbox/ монтируются томами из docker-compose.yml
ENV DATA_DIR=/app/data \
    OUTBOX_DIR=/app/outbox \
    QDRANT_URL=http://qdrant:6333

EXPOSE 8001
CMD ["python", "server.py"]
