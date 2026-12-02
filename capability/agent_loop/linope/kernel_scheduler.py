"""Shorten a selector before the caller names it on an existing load or show.

This script calls the kernel. It does not assemble a page or change one.
"""

from __future__ import annotations

import sys
from typing import Any

from kernel.scheduler.memory_space import CLASSES, parse_selector

SPAN = 6


def clamp_selector(question_address: str, selector: str, pid: int) -> tuple[str, str]:
    """The selector to name, and a notice when some rows were left out.

    A named selector whose every span is at most ``SPAN`` rows is returned unchanged.
    Otherwise the selector is the six message rows ending at this question.
    """

    named = selector.strip()
    if named and _bounded(parse_selector(named, CLASSES)):
        omitted = _before(parse_selector(named, CLASSES))
        return named, _notice(pid, named, omitted) if omitted else ""
    index = _message_index(question_address)
    if index is None:
        if not named:
            return "", ""
        return "", _notice(pid, "", named)
    start = max(0, index - (SPAN - 1))
    memory = _message_scope(question_address)
    kept = _span_text(memory, "message", start, index)
    if not named and start == 0:
        return kept, ""
    omitted = _outside(parse_selector(named, CLASSES), start, index) if named else ""
    if start > 0:
        earlier = _span_text(memory, "message", 0, start - 1)
        covered = any(part.endswith(f"message/0-{start - 1}") for part in omitted.split())
        if not covered:
            omitted = earlier if not omitted else f"{earlier} {omitted}"
    return kept, _notice(pid, kept, omitted)


def show_command(pid: int, selector: str, runtime: Any = None) -> str:
    """The existing ``show`` line, executed only when a runtime is open.

    An address longer than ``SPAN`` rows is not sent to ``dispatch.main``.
    """

    text = selector.strip()
    if not _fits(text):
        return _notice(pid, "", text)
    line = f"show {pid} {text}"
    if runtime is None:
        return line
    from kernel.command.dispatch import main as dispatch_main

    dispatch_main(
        ["show", str(pid), *text.split()],
        runtime=runtime,
        request={"line": line},
    )
    return line


def _fits(selector: str) -> bool:
    text = selector.strip()
    if not text:
        return False
    return _bounded(parse_selector(text, CLASSES))


def _message_index(address: str) -> int | None:
    text = address.strip()
    if not text:
        return None
    found: int | None = None
    for _memory, class_name, start, end in parse_selector(text, CLASSES):
        if class_name == "message" and start is not None and end is not None:
            found = end
    return found


def _message_scope(address: str) -> str | None:
    text = address.strip()
    if not text:
        return None
    for memory, class_name, _start, _end in parse_selector(text, CLASSES):
        if class_name == "message":
            return memory
    return None


def _bounded(parsed: list[tuple[str | None, str, int | None, int | None]]) -> bool:
    if not parsed:
        return False
    for _memory, _class_name, start, end in parsed:
        if start is None or end is None or end - start + 1 > SPAN:
            return False
    return True


def _before(parsed: list[tuple[str | None, str, int | None, int | None]]) -> str:
    parts: list[str] = []
    for memory, class_name, start, _end in parsed:
        if start is None or start <= 0:
            continue
        parts.append(_span_text(memory, class_name, 0, start - 1))
    return " ".join(parts)


def _outside(
    parsed: list[tuple[str | None, str, int | None, int | None]],
    kept_start: int,
    kept_end: int,
) -> str:
    parts: list[str] = []
    for memory, class_name, start, end in parsed:
        if class_name != "message":
            if start is None or end is None:
                prefix = f"{memory}/" if memory else ""
                parts.append(f"{prefix}{class_name}")
            else:
                parts.append(_span_text(memory, class_name, start, end))
            continue
        if start is None or end is None:
            prefix = f"{memory}/" if memory else ""
            parts.append(f"{prefix}message")
            continue
        if start < kept_start:
            parts.append(_span_text(memory, class_name, start, kept_start - 1))
        if end > kept_end:
            parts.append(_span_text(memory, class_name, kept_end + 1, end))
    return " ".join(parts)


def _span_text(memory: str | None, class_name: str, start: int, end: int) -> str:
    prefix = f"{memory}/" if memory else ""
    return f"{prefix}{class_name}/{start}-{end}"


def _notice(pid: int, kept: str, omitted: str) -> str:
    shown = kept or "this question"
    left = omitted or "rows outside this page"
    return (
        "The current context is outside the scheduler's range. "
        f"This page will use {shown}. "
        f"Left out: {left}. "
        "If these rows cannot complete the current task accurately, do not guess. "
        f"Ask for another address of at most {SPAN} rows. show {pid}"
    )


def main(argv: list[str] | None = None) -> int:
    """Print the shortened selector and any notice. Does not open a session."""

    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 2:
        print("usage: kernel_scheduler.py <pid> <question-address> [selector]", file=sys.stderr)
        return 2
    pid = int(args[0])
    selector, notice = clamp_selector(args[1], args[2] if len(args) > 2 else "", pid)
    if notice:
        print(notice)
    print(selector)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
