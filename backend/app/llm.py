"""Обёртка над GigaChat (function calling) для цикла агента.

Схемы функций строятся из каталога MCP-сервера (list_tools) — руками их хост не описывает.
К каждой функции хост добавляет обязательное поле `why`: модель в одну фразу объясняет, почему
делает именно этот шаг. Это попадает в трассу и сменный лист, а в MCP-сервер НЕ передаётся.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from gigachat import GigaChat
from gigachat.models import Chat, Function, FunctionParameters, Messages, MessagesRole
from gigachat.models.function_parameters_property import FunctionParametersProperty

from . import config

log = logging.getLogger(__name__)

WHY_DESCRIPTION = "Одной фразой: зачем нужен этот шаг, исходя из задачи и того, что вернули прошлые шаги."

_JSON_TO_GIGA_TYPE = {
    "string": "string",
    "integer": "integer",
    "number": "number",
    "boolean": "boolean",
}


@dataclass
class LLMReply:
    message: Messages
    content: str
    tool_name: str | None
    tool_args: dict
    tokens: int


def mcp_tools_to_functions(mcp_tools, only: list[str] | None = None) -> list[Function]:
    """MCP list_tools → functions для GigaChat (+ поле why)."""
    functions: list[Function] = []
    for tool in mcp_tools:
        if only is not None and tool.name not in only:
            continue
        schema = tool.input_schema or {"type": "object", "properties": {}}
        props_out: dict[str, FunctionParametersProperty] = {
            "why": FunctionParametersProperty(
                type="string", description=WHY_DESCRIPTION
            )
        }
        for name, prop in (schema.get("properties") or {}).items():
            enum = prop.get("enum")
            if enum is None and prop.get("const") is not None:
                enum = [prop["const"]]
            props_out[name] = FunctionParametersProperty(
                type=_JSON_TO_GIGA_TYPE.get(prop.get("type", "string"), "string"),
                description=(prop.get("description") or prop.get("title") or name),
                enum=[str(e) for e in enum] if enum else None,
            )
        required = ["why"] + [r for r in (schema.get("required") or []) if r != "why"]
        desc = " ".join((tool.description or tool.name).split("Args:")[0].split())
        functions.append(
            Function(
                name=tool.name,
                description=desc,
                parameters=FunctionParameters(
                    type="object", properties=props_out, required=required
                ),
            )
        )
    return functions


def schema_of(mcp_tools) -> dict[str, dict]:
    """name → JSON-схема аргументов (для проверки валидности действия на стороне хоста)."""
    return {t.name: (t.input_schema or {}) for t in mcp_tools}


class LLM:
    def __init__(self) -> None:
        self._client = GigaChat(
            credentials=config.GIGACHAT_CREDENTIALS,
            scope=config.GIGACHAT_SCOPE,
            model=config.GIGACHAT_MODEL,
            verify_ssl_certs=config.GIGACHAT_VERIFY_SSL,
            timeout=config.GIGACHAT_TIMEOUT,
        )

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:  # noqa: BLE001
            pass

    def chat(
        self, messages: list[Messages], functions: list[Function] | None
    ) -> LLMReply:
        """Один вызов модели. Повторяем при временных сбоях (сеть, 429/5xx)."""
        last_exc: Exception | None = None
        for attempt in range(config.LLM_RETRIES + 1):
            try:
                response = self._client.chat(
                    Chat(
                        model=config.GIGACHAT_MODEL,
                        messages=messages,
                        functions=functions or None,
                        function_call="auto" if functions else None,
                        temperature=config.LLM_TEMPERATURE,
                        max_tokens=config.LLM_MAX_TOKENS,
                    )
                )
                msg = response.choices[0].message
                fc = msg.function_call
                usage = getattr(response, "usage", None)
                return LLMReply(
                    message=msg,
                    content=(msg.content or "").strip(),
                    tool_name=(fc.name if fc and fc.name else None),
                    tool_args=dict((fc.arguments or {}) if fc else {}),
                    tokens=int(getattr(usage, "total_tokens", 0) or 0),
                )
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                log.warning("LLM call failed (attempt %s): %s", attempt + 1, exc)
                time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"Модель недоступна: {last_exc}") from last_exc


def system_message(text: str) -> Messages:
    return Messages(role=MessagesRole.SYSTEM, content=text)


def user_message(text: str) -> Messages:
    return Messages(role=MessagesRole.USER, content=text)


def function_message(name: str, content: str) -> Messages:
    return Messages(role=MessagesRole.FUNCTION, name=name, content=content)
