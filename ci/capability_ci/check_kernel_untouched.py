"""Fail when one change edits a capability script and the kernel.

Run: python ci/capability_ci/check_kernel_untouched.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT_SUFFIXES = {".py", ".mjs", ".ts", ".tsx"}


def violation(paths: list[str]) -> str:
    """Empty when this change may stand. Otherwise the two sides that collided."""

    scripts: list[str] = []
    kernel: list[str] = []
    for path in _normal(paths):
        suffix = Path(path).suffix.lower()
        if path.startswith("capability/") and suffix in SCRIPT_SUFFIXES:
            scripts.append(path)
        elif path == "kernel" or path.startswith("kernel/"):
            kernel.append(path)
    if not scripts or not kernel:
        return ""
    lines = ["A capability script change must not also change the kernel."]
    lines.extend(f"capability: {path}" for path in scripts)
    lines.extend(f"kernel: {path}" for path in kernel)
    return "\n".join(lines)


def changed_paths() -> list[str]:
    """Staged, unstaged, and untracked paths in this working tree."""

    found: list[str] = []
    for args in (
        ["git", "diff", "--name-only"],
        ["git", "diff", "--name-only", "--cached"],
        ["git", "ls-files", "--others", "--exclude-standard"],
    ):
        result = subprocess.run(
            args,
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        found.extend(line.strip() for line in result.stdout.splitlines() if line.strip())
    return list(dict.fromkeys(found))


def _normal(paths: list[str]) -> list[str]:
    seen: list[str] = []
    for raw in paths:
        path = raw.replace("\\", "/").lstrip("./")
        if path and path not in seen:
            seen.append(path)
    return seen


def main() -> int:
    if sys.argv[1:] == ['--kernel-migration']:
        # Explicit checked scope; the ordinary capability-only guard is unchanged.
        for script in ('check_rust_layout.py', 'check_boundary.py', 'check_test_mapping.py'):
            result = subprocess.run([sys.executable, str(ROOT / 'ci/kernel_ci' / script)], cwd=ROOT)
            if result.returncode:
                return result.returncode
        print('explicit native kernel migration scope passed')
        return 0
    if sys.argv[1:]:
        print('usage: check_kernel_untouched.py [--kernel-migration]')
        return 2
    report = violation(changed_paths())
    if report:
        print(report)
        return 1
    print("capability changes leave the kernel untouched")
    return 0


if __name__ == "__main__":
    sys.exit(main())
