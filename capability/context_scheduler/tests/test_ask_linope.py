"""A real conversation process asks the model with the prompts it stored."""

from __future__ import annotations

import json
from pathlib import Path

from kernel.command.events import CollectingEventSink
from kernel.command.process.clerk import KernelRuntime


def test_with_model_sends_the_prompts_and_returns_the_answer(monkeypatch) -> None:
    root = Path(__file__).resolve().parents[3]
    monkeypatch.chdir(root)
    sink = CollectingEventSink()
    clerk = KernelRuntime(sink)
    seen: list[object] = []

    def model_run(body: object, **_kwargs: object) -> str:
        seen.append(body)
        return "项目分析在这里"

    clerk.drive.model.run = model_run
    assert clerk.command("process start context_scheduler") is False
    pid = next(
        event.pid
        for event in sink.events
        if event.kind == "process.started" and event.pid
    )
    prompt = "capability/prompt/prompt_card/context_scheduler"
    try:
        assert clerk.serve(
            lines=[
                f"load tool {pid} forever -- {prompt}/identity.md",
                f"load tool {pid} forever -- {prompt}/system_02_tools.md",
                f"load tool {pid} with model -- 请你详细分析桌面上的Linope项目",
                "exit",
            ]
        ) == 0
    finally:
        for process in clerk.processes():
            if getattr(process, "is_alive", False):
                process.stop()

    assert seen
    text = seen[0] if isinstance(seen[0], str) else json.dumps(seen[0], ensure_ascii=False)
    assert "You are the linope agent" in text
    assert "Use the read tool" in text or "tools.read" in text
    assert "请你详细分析桌面上的Linope项目" in text
    completed = [
        event.data.get("value")
        for event in sink.events
        if event.kind == "command.completed"
        and "with model" in str(event.data.get("command") or "")
    ]
    assert completed == ["项目分析在这里"]
    failed = [event for event in sink.events if event.kind == "command.failed"]
    assert failed == []
