"""One sentence asks the model once. The next sentence waits for a free core."""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

from kernel.command.events import CollectingEventSink
from kernel.command.process.clerk import KernelRuntime
from kernel.scheduler.turn.drive import Drive
from kernel.scheduler.model_core.cores import Cores


class _Script:
    """One fake process that names a model."""

    def __init__(self, pid: int, name: str) -> None:
        self.pid = pid
        self.is_alive = True
        settings = {}
        if name == "context_scheduler":
            settings["model"] = "model.openai_chat_model"
        self.activation = SimpleNamespace(
            pid=pid,
            grants=(),
            definition=SimpleNamespace(instance_id=name),
            settings=settings,
        )


class _Multi(_Script):
    """One process that accepts a second turn."""

    def __init__(self, pid: int, name: str) -> None:
        super().__init__(pid, name)
        self.accepts_threads = True


def _body_text(body: object) -> str:
    if isinstance(body, str):
        return body
    return json.dumps(body, ensure_ascii=False)


def _admit(clerk: KernelRuntime, process: _Script, body: str) -> None:
    clerk.drive.admit_load(
        process,
        {"operation": "load", "kind": "tool", "body": body, "pid": process.pid},
        "tool",
        body,
        False,
        f"load tool {process.pid} with model -- {body}",
    )


def test_one_sentence_asks_once() -> None:
    seen: list[str] = []
    agent = _Script(41, "context_scheduler")
    sink = CollectingEventSink()
    clerk = KernelRuntime(sink)

    def model_run(body: object, **_kwargs: object) -> str:
        seen.append(_body_text(body))
        return "file-answer"

    clerk._items.append(("context_scheduler", agent))
    clerk.drive.model.run = model_run
    _admit(clerk, agent, "hello")
    assert clerk.serve(lines=["exit"]) == 0
    assert seen == ["hello"]
    assert agent.threads.first.program_counter == "done"
    assert agent.threads.first.registers["result"] == "file-answer"
    assert not any(event.kind == "turn.completed" for event in sink.events)


def test_a_second_sentence_waits_until_the_first_model_call_ends() -> None:
    order: list[str] = []
    guard = threading.Lock()
    release = threading.Event()
    first_started = threading.Event()
    reader = _Script(41, "context_scheduler")
    other = _Script(42, "context_scheduler")
    sink = CollectingEventSink()
    clerk = KernelRuntime(sink)
    clerk._items.extend(
        [
            ("context_scheduler", reader),
            ("context_scheduler", other),
        ]
    )

    def model_run(body: object, **_kwargs: object) -> str:
        text = _body_text(body)
        with guard:
            order.append("start:" + text)
        if "read the notes" in text:
            first_started.set()
            assert release.wait(3)
        with guard:
            order.append("end:" + text)
        if "read the notes" in text:
            return "notes-answer"
        return "sum-answer"

    clerk.drive.model.run = model_run
    _admit(clerk, reader, "read the notes")
    _admit(clerk, other, "what is one plus one")
    worker = threading.Thread(
        target=lambda: clerk.serve(lines=["exit"]),
        daemon=True,
    )
    worker.start()
    try:
        assert first_started.wait(3)
        time.sleep(0.15)
        with guard:
            assert order == ["start:read the notes"]
        release.set()
        worker.join(5)
        assert not worker.is_alive()
    finally:
        release.set()
        worker.join(5)
    with guard:
        found = list(order)
    assert found.index("end:read the notes") < found.index("start:what is one plus one")
    assert reader.threads.first.program_counter == "done"
    assert reader.threads.first.registers["result"] == "notes-answer"
    assert other.threads.first.program_counter == "done"
    assert other.threads.first.registers["result"] == "sum-answer"
    slots = [event.data.get("busy") for event in sink.events if event.kind == "model.slot"]
    assert True in slots
    assert False in slots


def test_a_second_message_to_a_threaded_process_is_a_new_task() -> None:
    started = threading.Event()
    release = threading.Event()
    agent = _Multi(76, "context_scheduler")
    sink = CollectingEventSink()
    clerk = KernelRuntime(sink)
    clerk._items.append(("context_scheduler", agent))

    def model_run(body: object, **_kwargs: object) -> str:
        text = _body_text(body)
        if "one" in text and "two" not in text:
            started.set()
            assert release.wait(3)
            return "first-done"
        return "second-done"

    clerk.drive.model.run = model_run
    _admit(clerk, agent, "one")
    _admit(clerk, agent, "two")
    worker = threading.Thread(
        target=lambda: clerk.serve(lines=["exit"]),
        daemon=True,
    )
    worker.start()
    try:
        assert started.wait(3)
        deadline = time.monotonic() + 3
        sibling = None
        while time.monotonic() < deadline:
            sibling = agent.threads.get("76.t1")
            if sibling is not None and sibling.registers.get("question") == "two":
                break
            time.sleep(0.01)
        assert sibling is not None
        assert sibling.registers.get("question") == "two"
        assert not any(
            event.kind == "command.failed"
            and event.data.get("error", {}).get("message") == "process_busy"
            for event in sink.events
        )
        assert agent.threads.first.registers.get("question") == "one"
        release.set()
        worker.join(5)
        assert not worker.is_alive()
    finally:
        release.set()
        worker.join(5)
    assert agent.threads.first.program_counter == "done"
    assert agent.threads.first.registers["result"] == "first-done"
    finished = agent.threads.get("76.t1")
    assert finished is not None
    assert finished.program_counter == "done"
    assert finished.registers["result"] == "second-done"


def test_a_second_message_to_a_busy_process_is_refused() -> None:
    started = threading.Event()
    release = threading.Event()
    agent = _Script(41, "context_scheduler")
    sink = CollectingEventSink()
    clerk = KernelRuntime(sink)
    clerk._items.append(("context_scheduler", agent))

    def model_run(body: object, **_kwargs: object) -> str:
        del body
        started.set()
        assert release.wait(3)
        return "first-done"

    clerk.drive.model.run = model_run
    _admit(clerk, agent, "hello")
    worker = threading.Thread(
        target=lambda: clerk.serve(
            lines=[
                "load tool 41 with model -- again",
                "exit",
            ]
        ),
        daemon=True,
    )
    worker.start()
    try:
        assert started.wait(3)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if any(
                event.kind == "command.failed"
                and event.data.get("error", {}).get("message") == "process_busy"
                for event in sink.events
            ):
                break
            time.sleep(0.01)
        assert any(
            event.kind == "command.failed"
            and event.data.get("error", {}).get("message") == "process_busy"
            for event in list(sink.events)
        )
        release.set()
        worker.join(5)
        assert not worker.is_alive()
    finally:
        release.set()
        worker.join(5)
    assert agent.threads.first.program_counter == "done"
    assert agent.threads.first.registers["result"] == "first-done"


def test_two_cores_run_together_and_the_next_sentence_takes_the_first_free_core() -> None:
    started: dict[int, threading.Event] = {
        0: threading.Event(),
        1: threading.Event(),
    }
    started_third = threading.Event()
    release = {0: threading.Event(), 1: threading.Event()}
    calls: list[tuple[int, str]] = []
    guard = threading.Lock()

    first = _Script(41, "context_scheduler")
    second = _Script(42, "context_scheduler")
    third = _Script(43, "context_scheduler")
    sink = CollectingEventSink()
    clerk = KernelRuntime(sink)
    cores = Cores(2)
    clerk._drive = Drive(clerk, cores=cores)
    clerk._items.extend(
        [
            ("context_scheduler", first),
            ("context_scheduler", second),
            ("context_scheduler", third),
        ]
    )

    def run_on(core: int, body: object, **_kwargs: object) -> str:
        raw = _body_text(body)
        text = next((name for name in ("third", "second", "first") if name in raw), raw)
        with guard:
            calls.append((core, text))
        if text == "third":
            started_third.set()
            return "third-answer"
        started[core].set()
        assert release[core].wait(3)
        return f"{text}-answer"

    cores.model_for(0).run = lambda body, **kwargs: run_on(0, body, **kwargs)
    cores.model_for(1).run = lambda body, **kwargs: run_on(1, body, **kwargs)
    _admit(clerk, first, "first")
    _admit(clerk, second, "second")
    _admit(clerk, third, "third")

    worker = threading.Thread(
        target=lambda: clerk.serve(lines=["exit"]),
        daemon=True,
    )
    worker.start()
    try:
        assert started[0].wait(3)
        assert started[1].wait(3)
        release[0].set()
        assert started_third.wait(3)
        release[1].set()
        worker.join(timeout=5)
        assert not worker.is_alive()
    finally:
        release[0].set()
        release[1].set()
        worker.join(timeout=5)

    assert calls[:2] in ([(0, "first"), (1, "second")], [(1, "second"), (0, "first")])
    assert (0, "third") in calls
    assert first.threads.first.registers["result"] == "first-answer"
    assert second.threads.first.registers["result"] == "second-answer"
    assert third.threads.first.registers["result"] == "third-answer"
    assert first.threads.first.program_counter == "done"
    assert third.threads.first.program_counter == "done"
