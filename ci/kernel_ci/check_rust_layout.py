"""Fail if native migration introduces a new source directory.

Cargo's ignored target output and Python caches are build artifacts, not a
second source layout. The source directory baseline is the approved commit.
"""

from __future__ import annotations

import os
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE = "b6263ff6"


def main() -> int:
    directories = set(subprocess.check_output(
        ["git", "ls-tree", "-d", "-r", "--name-only", BASELINE],
        cwd=ROOT, text=True, encoding="utf-8",
    ).splitlines())
    failures: list[str] = []
    rust_files = 0
    for folder, children, files in os.walk(ROOT / "kernel"):
        children[:] = [name for name in children if name not in {"target", "__pycache__"}]
        for name in files:
            if not name.endswith(".rs"):
                continue
            rust_files += 1
            parent = Path(folder).relative_to(ROOT).as_posix()
            if parent not in directories:
                failures.append(f"new Rust source directory: {parent}")
    missing = [name for name in directories if name.startswith("kernel/") and not (ROOT / name).is_dir()]
    failures.extend(f"removed kernel directory: {name}" for name in missing)
    manifest = tomllib.loads((ROOT / "kernel/Cargo.toml").read_text(encoding="utf-8"))
    if manifest.get("lib", {}).get("path") != "lib.rs":
        failures.append("kernel Cargo library must use existing directory root: lib.rs")
    if failures:
        print("\n".join(sorted(set(failures))))
        return 1
    print(f"Rust source layout preserved: {rust_files} files in existing directories")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
