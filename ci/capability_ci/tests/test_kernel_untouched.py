"""A capability script change may not include kernel files in the same diff."""

import importlib.util
from pathlib import Path


def _check():
    path = Path(__file__).resolve().parents[1] / "check_kernel_untouched.py"
    spec = importlib.util.spec_from_file_location("check_kernel_untouched", path)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_a_capability_script_and_the_kernel_fail_together() -> None:
    report = _check().violation([
        "capability/context_scheduler/kernel_scheduler.py",
        "kernel/scheduler/turn/drive.py",
    ])
    assert "capability/context_scheduler/kernel_scheduler.py" in report
    assert "kernel/scheduler/turn/drive.py" in report


def test_kernel_only_or_capability_notes_pass() -> None:
    check = _check()
    assert check.violation(["kernel/scheduler/turn/drive.py"]) == ""
    assert check.violation([
        "capability/context_scheduler/README.md",
        "kernel/scheduler/turn/README.md",
    ]) == ""
