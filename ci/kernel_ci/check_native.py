"""Native migration gate. Python is a CI tool, never the kernel runtime.

Install pytest/httpx/mcp to also pass --external. Run this same gate on each
target platform; a Windows result does not validate Linux/macOS host adapters.
"""
from __future__ import annotations
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--external', action='store_true')
    args = parser.parse_args()
    environment = {**os.environ, 'LINOPE_TEST_PYTHON': sys.executable, 'PYTHONPATH': str(ROOT)}
    manifest = str(ROOT / 'kernel/Cargo.toml')
    metadata = json.loads(subprocess.check_output(
        ['cargo', 'metadata', '--manifest-path', manifest, '--format-version', '1', '--no-deps', '--locked'],
        cwd=ROOT, env=environment, text=True, encoding='utf-8',
    ))
    suffix = '.exe' if os.name == 'nt' else ''
    environment['LINOPE_KERNEL'] = str(Path(metadata['target_directory']) / 'debug' / f'linope-kernel{suffix}')
    commands = [
        ['cargo', 'fmt', '--manifest-path', manifest, '--check'],
        ['cargo', 'clippy', '--manifest-path', manifest, '--locked', '--all-targets', '--features', 'test-peer', '--', '-D', 'warnings'],
        ['cargo', 'test', '--manifest-path', manifest, '--locked', '--features', 'test-peer', '--', '--include-ignored'],
        [sys.executable, str(ROOT / 'ci/capability_ci/check_kernel_untouched.py'), '--kernel-migration'],
    ]
    if args.external:
        commands.append([sys.executable, '-m', 'pytest', 'capability', 'connection/tests', 'bindings/tests', 'ci/capability_ci/tests', '-q', '--import-mode=importlib'])
    for command in commands:
        subprocess.run(command, cwd=ROOT, env=environment, check=True)

if __name__ == '__main__':
    main()
