"""Человекочитаемое описание исключений.

MCP-клиент и asyncio.TaskGroup заворачивают ЛЮБУЮ ошибку внутри `async with open_session()`
в ExceptionGroup, и str(exc) даёт бесполезное «unhandled errors in a TaskGroup (1 sub-exception)».
Здесь группа разворачивается до настоящих причин.
"""

from __future__ import annotations


def root_causes(exc: BaseException) -> list[BaseException]:
    if isinstance(exc, BaseExceptionGroup):
        out: list[BaseException] = []
        for sub in exc.exceptions:
            out.extend(root_causes(sub))
        return out
    return [exc]


def describe_exc(exc: BaseException, limit: int = 600) -> str:
    """'ТипОшибки: текст' для каждой настоящей причины (через ' | ')."""
    parts = []
    for c in root_causes(exc):
        text = str(c).strip() or "(без текста)"
        # у httpx/gigachat ошибок цепочка причин часто важнее текста обёртки
        if c.__cause__ is not None and str(c.__cause__).strip() not in text:
            text += f" ← {type(c.__cause__).__name__}: {c.__cause__}"
        parts.append(f"{type(c).__name__}: {text}")
    return (" | ".join(parts))[:limit]
