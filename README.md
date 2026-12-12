# ПромТех — помощник смены

Репозиторий с кодом занятий по курсу: https://github.com/IgorK97/ai-engineering-course

## Запуск (две команды)

Нужны Docker + Docker Compose и ключ GigaChat API.

```bash
cp .env.example .env        # в новом файле нужно вписать GIGACHAT_CREDENTIALS
docker compose up --build
```

Откройте http://localhost:8080 (порт меняется переменной `FRONTEND_PORT`).
Наружу опубликован только frontend; Qdrant, MCP и backend живут во внутренней сети `promtech_shift_net`, тома и проект названы `promtech-shift*` — конфликтов с другими проектами нет.

Результаты прогонов сохраняются в папку outbox. Хост расположен в папке backend, mcp — в папке mcp_server, фронтенд — в папке frontend. В папке outbox/demo есть готовые примеры прогонов

**Остановка и сброс:** `docker compose down` (индекс сохраняется) · `docker compose down -v` (с удалением индекса). ЧТобы пересобрать, можно повторно запустить команду `docker compose up --build`