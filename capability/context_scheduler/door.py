"""Ask the kernel to run one command line and wait for its result.

The conversation process decides what to send. The kernel runs the line.
"""

from __future__ import annotations

import json
import sys
from typing import Any


def run_line(line: str) -> Any:
    """Send one command to the kernel and return its value."""

    from capability import process_adapter

    session = process_adapter._session
    if session is None:
        raise RuntimeError("No kernel command connection is open")
    return session.call({"line": line})
