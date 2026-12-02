"""The model page: a projection of one pointer space plus the actions offered now.

Hypermedia only carries links. Which memory resource and which commands are on
the page is decided here.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kernel.hypermedia.handle import opaque
from kernel.hypermedia.link import Link
from kernel.hypermedia.memory_page import ANSWER, memory_page
from kernel.hypermedia.representation import Representation


@dataclass(frozen=True)
class CommandOffer:
    """One command line the page offers right now.

    ``start`` offers ``process start <capability>``. ``tool`` offers
    ``load tool <pid> -- `` for a tool that is up and sleeping. ``ask`` offers
    ``ask <pid> -- `` for a model that is up and sleeping.
    """

    way: str
    capability: str
    pid: int = 0
    schema: dict[str, Any] = field(default_factory=dict)

    @property
    def relation(self) -> str:
        return f"{self.way}:{self.capability}"

    @property
    def pointer(self) -> str:
        if self.way == "start":
            return f"process start {self.capability}"
        if self.way == "ask":
            return f"ask {self.pid} -- "
        return f"load tool {self.pid} -- "


def load_program_table() -> dict[str, Any]:
    """The capability table this checkout already wrote."""

    path = Path(__file__).resolve().parents[2] / "capability" / "programs.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def catalog_offers(
    names: list[str],
    catalog: dict[str, Any],
    running: dict[str, int],
) -> tuple[CommandOffer, ...]:
    """One link per configured tool that has a schema.

    A name with no schema stays off the page. A tool that is not up yet
    offers ``process start``. A tool that is up offers ``load tool``.
    """

    offers: list[CommandOffer] = []
    for capability in names:
        row = catalog.get(capability)
        schemas = row.get("schemas") if isinstance(row, dict) else None
        if not isinstance(schemas, list):
            continue
        usable = [item for item in schemas if isinstance(item, dict)]
        if not usable:
            continue
        pid = int(running.get(capability) or 0)
        if pid <= 0:
            parameters = usable[0].get("parameters")
            offers.append(CommandOffer(
                way="start",
                capability=capability,
                schema=parameters if isinstance(parameters, dict) else {},
            ))
            continue
        for schema in usable:
            parameters = schema.get("parameters")
            offers.append(CommandOffer(
                way="tool",
                capability=capability,
                pid=pid,
                schema=parameters if isinstance(parameters, dict) else {},
            ))
    return tuple(offers)


def read_model_reply(text: str, offers: tuple[CommandOffer, ...]) -> tuple[str, Any]:
    """Commands from the page, a plain answer, or a rejection.

    The result is ``("answer", text)``, ``("commands", [line, ...])``, or
    ``("reject", {error, got, allowed})``. Every command line must be on the
    page. One line that is not rejects the whole reply.
    """

    pointers = [offer.pointer for offer in offers]
    stripped = text.strip()
    pointer = _pointer_payload(stripped)
    if pointer is not None:
        line = _line_from_pointer(pointer)
        if line == "answer":
            body = pointer.get("body")
            return "answer", "" if body is None else _as_text(body)
        if _matches_offer(line, pointers):
            return "commands", [line]
        return "reject", {
            "error": "This reply does not match a link on the page",
            "got": line,
            "allowed": pointers,
        }
    commands = [line.strip() for line in text.splitlines() if _looks_like_command(line.strip())]
    if len(commands) == 1 and commands[0] == "answer":
        prose = "\n".join(
            line for line in text.splitlines() if line.strip() != "answer"
        ).strip()
        return "answer", prose
    if commands:
        if all(line != "answer" and _matches_offer(line, pointers) for line in commands):
            return "commands", commands
        return "reject", {
            "error": "This reply does not match a link on the page",
            "got": stripped,
            "allowed": pointers,
        }
    return "answer", stripped


def _pointer_payload(text: str) -> dict[str, Any] | None:
    if not text.startswith("{"):
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    if isinstance(payload, dict) and "pointer" in payload:
        return payload
    return None


def _line_from_pointer(payload: dict[str, Any]) -> str:
    pointer = str(payload.get("pointer") or "").strip()
    body = payload.get("body")
    if body not in (None, "") and (pointer.endswith(" -- ") or pointer.endswith("-- ")):
        extra = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
        return pointer + extra
    return pointer


def _looks_like_command(line: str) -> bool:
    if line == "answer":
        return True
    return line.startswith(("process start ", "load tool ", "ask ", "show "))


def _matches_offer(line: str, offers: list[str]) -> bool:
    for pointer in offers:
        if line == pointer:
            return True
        if pointer.endswith(" -- ") and line.startswith(pointer):
            return True
    return False


def _as_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def model_page(
    rows: list[dict[str, Any]],
    *,
    scope: str,
    seq: int,
    commands: tuple[CommandOffer, ...] = (),
    read: list[dict[str, Any]] | None = None,
    state: str | None = None,
) -> Representation:
    """The current delivery, then the actions offered now. No address catalog."""

    page = memory_page(rows, scope=scope, seq=seq, read=read, state=state)
    facts = dict(page.facts)
    details = dict(facts.get("details") or {})
    links = list(page.links)
    for offer in commands:
        links.append(Link(offer.relation, offer.pointer, opaque(scope, seq, offer.pointer)))
        detail: dict[str, Any] = {"capability": offer.capability}
        if offer.pid:
            detail["pid"] = offer.pid
        if offer.schema:
            detail["schema"] = offer.schema
        details[offer.relation] = detail
    if scope:
        links.append(Link("memory", scope, opaque(scope, seq, "memory")))
        details["memory"] = {"scope": scope}
    links.append(Link(ANSWER, ANSWER, opaque(scope, seq, ANSWER)))
    facts["details"] = details
    return Representation(facts, tuple(links))
