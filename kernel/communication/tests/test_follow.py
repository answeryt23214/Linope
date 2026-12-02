"""A conversation turn runs on the kernel task, through the same command door."""

import sys
from pathlib import Path

from kernel.command.events import CollectingEventSink
from kernel.command.process.clerk import KernelRuntime
from kernel.command.process.listen import ask_ping
from kernel.process.declaration import ProcessDeclaration, ResourceClaim
from kernel.process.ledger import ProcessLedger
from kernel.process.process_creat.instances import CapabilityDefinition
from kernel.process.reconcile import ProcessReconciler
from kernel.process.resource_record import ProcessResourceBook
from kernel.resource.lease import ResourceLeaseManager
from kernel.resource.pool import ResourcePool


def test_agent_loop_turn_uses_the_kernel(tmp_path: Path, monkeypatch) -> None:
    seen: list[str] = []

    def execute_line(text: str, service=None) -> str | dict:
        del service
        seen.append(text)
        if text.startswith("process start tools.ask_user"):
            return {"processes": [{"pid": 8, "capability": "tools.ask_user"}]}
        if text.startswith("load tool "):
            return "read-only file system"
        return ""

    monkeypatch.setattr("kernel.command.process.clerk.execute_line", execute_line)
    pool = ResourcePool(ResourceLeaseManager())
    book = ProcessResourceBook(ProcessLedger(tmp_path / "ledger.json"))
    process = ProcessReconciler(pool, book).start(
        ProcessDeclaration(
            capability="agent_loop",
            resources=(ResourceClaim(kind="memory", identity={"scope": "chat"}),),
            settings={
                "model": "model.openai_chat_model",
                "tools": ["tools.ask_user"],
            },
        ),
        definition=CapabilityDefinition(
            instance_id="agent_loop",
            argv=(
                sys.executable,
                "-m",
                "capability.program",
                "capability/agent_loop/seat_plugin.py",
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
    clerk._items.append(("agent_loop", process))
    calls = {"n": 0}

    def model_run(body: object, **_kwargs: object) -> str:
        del body
        calls["n"] += 1
        if calls["n"] == 1:
            return "process start tools.ask_user"
        if calls["n"] == 2:
            return 'load tool 8 -- {"file_path": "../outside"}'
        return "The file is blocked."

    clerk.drive.model.run = model_run
    try:
        assert clerk.serve(
            lines=[f"load message {process.pid} -- read the file outside the room", "exit"]
        ) == 0
    finally:
        if process.is_alive:
            process.stop()
    assert calls["n"] == 3
    assert any(line.startswith("process start tools.ask_user") for line in seen)
    assert any(line.startswith("load tool 8 -- ") for line in seen)
    assert any(
        event.kind == "turn.completed" and event.data.get("result") == "The file is blocked."
        for event in sink.events
    )
    assert all("bwrap" not in line for line in seen)
