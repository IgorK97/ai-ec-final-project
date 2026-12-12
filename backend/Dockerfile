FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# data/ (read-only) и outbox/ монтируются томами из docker-compose.yml
ENV DATA_DIR=/app/data \
    OUTBOX_DIR=/app/outbox \
    MCP_URL=http://mcp:8001/mcp

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
