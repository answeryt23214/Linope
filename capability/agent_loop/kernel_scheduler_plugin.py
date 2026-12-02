"""Shorten a memory selector. This process does not call show."""

from __future__ import annotations

from typing import Any

from capability.agent_loop.linope.kernel_scheduler import clamp_selector


SCHEMA: dict[str, Any] = {
    "name": "kernel_scheduler",
    "description": "Shorten a memory selector to at most six rows and name the rows left out.",
    "parameters": {
        "type": "object",
        "properties": {
            "pid": {
                "type": "number",
                "description": "The conversation process whose rows are named.",
            },
            "question_address": {
                "type": "string",
                "description": "Address of the question this page ends on.",
            },
            "selector": {
                "type": "string",
                "description": "Selector to shorten. Empty keeps the six rows ending at the question.",
            },
        },
        "required": ["pid", "question_address"],
    },
}


def tool_schemas() -> list[dict[str, Any]]:
    return [SCHEMA]


def load(kind: str, body: Any = None, call_params: dict[str, Any] | None = None) -> str:
    """Accept one tool call and return the shortened selector."""

    del call_params
    if kind != "tool":
        raise ValueError(f"This process cannot load {kind}")
    if not isinstance(body, dict):
        raise TypeError("tool content must be a mapping")
    return shorten(body)


def shorten(arguments: dict[str, Any]) -> str:
    """The notice, when rows are left out, then the selector to name."""

    pid = _pid(arguments.get("pid"))
    if pid is None:
        return "pid must be a number"
    address = arguments.get("question_address")
    if not isinstance(address, str) or not address.strip():
        return "question_address is required"
    selector = arguments.get("selector") or ""
    if not isinstance(selector, str):
        return "selector must be a string"
    try:
        kept, notice = clamp_selector(address, selector, pid)
    except (TypeError, ValueError) as exc:
        return str(exc)
    if notice:
        return f"{notice}\n{kept}"
    return kept


def capability_profile(capability_id: str, changes: Any) -> Any:
    """This process leases a tool. It does not read files."""

    del changes
    from kernel.process.declaration import ProcessDeclaration, ResourceClaim
    from kernel.resource.definition import ResourceKind

    return ProcessDeclaration(
        capability=capability_id,
        resources=(
            ResourceClaim(kind=ResourceKind.TOOL, identity={"id": capability_id}),
        ),
    )


def _pid(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)
