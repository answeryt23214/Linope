"""Turn this process's stored prompts and one question into a model body.

The kernel already stored the rows. This module only decides which of them
go out on ``model run``.
"""

from __future__ import annotations

from typing import Any


def model_body(system: str, question: str, rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """System prompts, then the earlier rows, then this question."""

    messages: list[dict[str, str]] = []
    if system:
        messages.append({"role": "system", "content": system})
    for item in rows or []:
        if item.get("real") == "system" or item.get("kind") == "system":
            continue
        content = str(item.get("content") or "")
        if not content or content == question:
            continue
        kind = str(item.get("kind") or "user")
        role = kind if kind in {"user", "model", "tool"} else "user"
        messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": question})
    return {"messages": messages}
