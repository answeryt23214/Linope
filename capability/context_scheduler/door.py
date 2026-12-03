"""Ask the kernel to run one command line and wait for its result.

The conversation process decides what to send. The kernel runs the line.
"""

from __future__ import annotations

import json
import sys
from typing import Any


def run_line(line: str) -> Any:
    """Send one command to the kernel and return its value."""

    sys.stdout.write(json.dumps({"event": "command", "line": line}, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    while True:
        raw = sys.stdin.readline()
        if not raw:
            raise RuntimeError("The kernel closed the command door")
        try:
            reply = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(reply, dict) or reply.get("event") != "command_result":
            continue
        error = str(reply.get("error") or "")
        if error:
            raise RuntimeError(error)
        return reply.get("result")
