"""Render one-shot native kernel values for a human host."""
from __future__ import annotations
import json
import os
import subprocess
import sys
from pathlib import Path
from connection.transport.kernel_session import kernel_command


def run(argv: list[str]) -> int:
    environment = {**os.environ, 'LINOPE_ROOT': os.environ.get('LINOPE_ROOT', str(Path(__file__).resolve().parents[1])), 'LINOPE_PYTHON': os.environ.get('LINOPE_PYTHON', sys.executable)}
    try:
        if argv[:1] in (['session'], ['terminal']):
            return subprocess.call([*kernel_command(), *argv], env=environment)
        completed = subprocess.run([*kernel_command(), *argv], env=environment, text=True, encoding='utf-8', capture_output=True)
        result = json.loads(completed.stdout)
    except (OSError, RuntimeError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 2
    if not result.get('ok'):
        print(str((result.get('error') or {}).get('message') or 'kernel command failed'), file=sys.stderr)
        return 2
    value = result.get('value')
    if value is not None:
        print(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))
    return completed.returncode
