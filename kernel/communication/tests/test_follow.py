"""A conversation turn runs on the kernel task, through the same command door."""

import sys
from pathlib import Path

from kernel.command.events import CollectingEventSink, bind_event_sink, reset_event_sink
from kernel.command.process.clerk import KernelRuntime
from kernel.command.process.listen import ask_ping
from kernel.process.declaration import ProcessDeclaration, ResourceClaim
from kernel.process.ledger import ProcessLedger
from kernel.process.process_creat.instances import CapabilityDefinition
from kernel.process.reconcile import ProcessReconciler
from kernel.process.resource_record import ProcessResourceBook
from kernel.resource.lease import ResourceLeaseManager
from kernel.resource.pool import ResourcePool


def test_context_scheduler_turn_uses_the_kernel(tmp_path: Path, monkeypatch) -> None:
    from kernel.command.process.clerk import execute_line as real_execute

    seen: list[str] = []

    def execute_line(text: str, service=None) -> str | dict:
        seen.append(text)
        if text.startswith("model run") or text.startswith("show "):
            return real_execute(text, service)
        return ""

    monkeypatch.setattr("kernel.command.process.clerk.execute_line", execute_line)
    pool = ResourcePool(ResourceLeaseManager())
    book = ProcessResourceBook(ProcessLedger(tmp_path / "ledger.json"))
    process = ProcessReconciler(pool, book).start(
        ProcessDeclaration(
            capability="context_scheduler",
            resources=(ResourceClaim(kind="memory", identity={"scope": "chat"}),),
            settings={
                "model": "model.openai_chat_model",
                "tools": ["tools.ask_user"],
            },
        ),
        definition=CapabilityDefinition(
            instance_id="context_scheduler",
            argv=(
                sys.executable,
                "-m",
                "capability.program",
                "capability/context_scheduler/seat_plugin.py",
            ),
        ),
    )

    class _Door:
        def __init__(self, item: object) -> None:
            self._item = item

        def processes(self) -> tuple:
            return (self._item,)

    assert ask_ping(_Door(process), process.pid, timeout=20) is not None
    sink = CollectingEventSink()
    clerk = KernelRuntime(sink)
    clerk._items.append(("context_scheduler", process))
    calls = {"n": 0}

    def model_run(body: object, **_kwargs: object) -> str:
        del body
        calls["n"] += 1
        return "The file is blocked."

    clerk.drive.model.run = model_run
    token = bind_event_sink(sink)
    try:
        assert clerk.serve(
            lines=[f"load tool {process.pid} with model -- read the file outside the room", "exit"]
        ) == 0
    finally:
        reset_event_sink(token)
        if process.is_alive:
            process.stop()
    assert calls["n"] == 1
    completed = [
        event.data.get("value")
        for event in sink.events
        if event.kind == "command.completed" and "with model" in str(event.data.get("command") or "")
    ]
    assert completed == ["The file is blocked."]
    assert not any(line.startswith("process start ") for line in seen)
    assert all("bwrap" not in line for line in seen)
