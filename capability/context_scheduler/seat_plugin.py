"""The conversation process. It holds memory and decides what the model sees."""

from __future__ import annotations

import json
import os
import shlex
from typing import Any

from capability.context_scheduler.compose import model_body
from capability.context_scheduler.door import run_line
from capability.model.model_runtime.blocks import turn_from_payload
from capability.process_adapter import _looks_like_command, _pointer_payload


def load(kind: str, body: Any = None, call_params: dict[str, Any] | None = None) -> str:
    """Ask the model with this process's prompts, or refuse another kind."""

    del call_params
    if kind != "tool":
        raise ValueError(f"This process cannot load {kind}")
    question = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
    return _ask(question)


def _ask(question: str) -> str:
    pid = str(os.environ.get("LINOPE_PID") or "").strip()
    if not pid:
        raise RuntimeError("This process has no pid")
    page = run_line(f"show {pid}")
    system, rows = _memory(page)
    messages = list(model_body(system, question, rows)["messages"])
    for _ in range(8):
        payload = json.dumps({"messages": messages}, ensure_ascii=False)
        reply = run_line("model run -- " + shlex.quote(payload))
        text = _reply_text(reply)
        kind, line = _decision(text)
        if kind == "answer":
            return line
        if kind == "command":
            messages.append({"role": "user", "content": _command_page(line, _run_command(line))})
            continue
        messages.append({"role": "user", "content": _rejection(text)})
    raise RuntimeError("The model kept returning command lines")


def _memory(page: Any) -> tuple[str, list[dict[str, Any]]]:
    memory = page.get("memory") if isinstance(page, dict) else None
    if not isinstance(memory, dict):
        return "", []
    system = str(memory.get("system") or "")
    rows = [item for item in memory.get("items") or [] if isinstance(item, dict)]
    if not system:
        for item in rows:
            if item.get("real") == "system" or item.get("kind") == "system":
                system = str(item.get("content") or "")
                break
    return system, rows


def _reply_text(reply: Any) -> str:
    """Text blocks only. A plain string stays as written. Reasoning is ignored."""

    turn = turn_from_payload(reply)
    if turn is not None:
        return turn.text()
    if isinstance(reply, str):
        return reply
    try:
        return json.dumps(reply, ensure_ascii=False)
    except TypeError:
        return str(reply)


def _decision(text: str) -> tuple[str, str]:
    """One command, a rejection, or the answer to return.

    A pointer that ends with `` -- `` keeps that space and then the body.
    Several command lines, or a command wrapped in prose, are not executed.
    """

    stripped = _strip_fence(text.strip())
    pointer = _pointer_payload(stripped)
    if pointer is not None:
        line = _command_from_pointer(pointer)
        if line == "answer":
            body = pointer.get("body")
            return "answer", "" if body is None else _as_text(body)
        if _executable(line):
            return "command", line
        return "reject", stripped
    lines = [line.strip() for line in stripped.splitlines() if line.strip()]
    commands = [line for line in lines if _executable(line)]
    if len(lines) == 1 and len(commands) == 1:
        return "command", commands[0]
    if commands:
        return "reject", stripped
    return "answer", stripped


def _command_from_pointer(payload: dict[str, Any]) -> str:
    """One command line from a pointer.

    The page helper strips the pointer before it looks for `` -- ``, so a
    pointer of ``load tool 12 -- `` would lose its body. The space stays here.
    """

    raw = str(payload.get("pointer") or "")
    pointer = raw.strip()
    body = payload.get("body")
    if body not in (None, "") and (raw.endswith(" -- ") or raw.endswith("-- ")):
        extra = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
        return raw + extra
    return pointer


def _executable(line: str) -> bool:
    return line != "answer" and _looks_like_command(line)


def _strip_fence(text: str) -> str:
    lines = text.splitlines()
    if len(lines) >= 2 and lines[0].startswith("```") and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1]).strip()
    return text


def _run_command(line: str) -> str:
    try:
        return _result_text(run_line(line))
    except Exception as exc:
        return str(exc) or type(exc).__name__


def _command_page(line: str, result: str) -> str:
    return json.dumps({"command": line, "result": result}, ensure_ascii=False)


def _rejection(text: str) -> str:
    return json.dumps(
        {"error": "一次只能一条", "got": text},
        ensure_ascii=False,
    )


def _result_text(result: Any) -> str:
    if result is None:
        return ""
    if isinstance(result, str):
        return result
    try:
        return json.dumps(result, ensure_ascii=False)
    except TypeError:
        return str(result)


def _as_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)
