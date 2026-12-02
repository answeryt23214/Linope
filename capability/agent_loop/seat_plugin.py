"""The conversation process. It holds memory. The kernel task walks the turn."""

from __future__ import annotations

from typing import Any


def load(kind: str, body: Any = None, call_params: dict[str, Any] | None = None) -> str:
    """Accept a direct load. The turn itself is the task program counter."""

    del body, call_params
    if kind != "message":
        raise ValueError(f"This process cannot load {kind}")
    return ""
