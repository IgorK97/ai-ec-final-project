"""Клиент MCP (streamable HTTP): хост общается с контуром систем только через этот модуль."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from . import config


class MCPSession:
    def __init__(self, session: ClientSession) -> None:
        self._session = session
        self.tools: list[Any] = []

    async def load_catalog(self) -> list[Any]:
        listed = await self._session.list_tools()
        self.tools = list(listed.tools)
        return self.tools

    async def call(self, name: str, args: dict) -> dict:
        """Вызов tool → всегда dict. Сбой протокола/сервера превращается в {"ok": False, "error": ...}."""
        try:
            result = await self._session.call_tool(name, args)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"MCP: вызов {name} не удался: {exc}"}

        text = ""
        for block in result.content or []:
            if getattr(block, "text", None):
                text = block.text
                break
        if getattr(result, "is_error", False):
            return {"ok": False, "error": text or f"MCP: {name} вернул ошибку"}
        try:
            data = json.loads(text)
        except (TypeError, ValueError):
            return {"ok": False, "error": f"MCP: {name} вернул не-JSON: {text[:200]}"}
        return data if isinstance(data, dict) else {"ok": True, "value": data}


@asynccontextmanager
async def open_session() -> AsyncIterator[MCPSession]:
    async with streamable_http_client(config.MCP_URL) as streams:
        read, write = streams[0], streams[1]
        async with ClientSession(read, write) as session:
            await session.initialize()
            wrapper = MCPSession(session)
            await wrapper.load_catalog()
            yield wrapper
