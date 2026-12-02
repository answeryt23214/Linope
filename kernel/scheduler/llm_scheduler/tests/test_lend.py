"""A file read lends the model to the process that is ready to ask."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from queue import Empty, Queue
from types import SimpleNamespace

from kernel.command.events import CollectingEventSink
from kernel.command.process.clerk import KernelRuntime
from kernel.scheduler.llm_scheduler.drive import Drive
from kernel.scheduler.model_scheduler.cores import Cores


class _Script:
    """One fake process. Each reply uncovers the next line it wants to say."""

    def __init__(
        self,
        pid: int,
        name: str,
        script: list[dict[str, str]],
        *,
        slot: str = "",
    ) -> None:
        self.pid = pid
        self.is_alive = True
        settings = {"slot": slot} if slot else {}
        self.activation = SimpleNamespace(
            pid=pid,
            grants=(),
            definition=SimpleNamespace(instance_id=name),
            settings=settings,
        )
        self._script = list(script)
        self._box: Queue[dict[str, str]] = Queue()
        self._open = False

    def begin_exchange(
        self,
        message: dict,
        on_notice: object = None,
        *,
        wait: float | None = 0,
    ) -> bool:
        del message, on_notice, wait
        if self._open:
            raise RuntimeError("This process is already being asked")
        self._open = True
        self._push()
        return True

    def next_line(self, timeout: float | None) -> dict[str, str] | None:
        del timeout
        try:
            return self._box.get_nowait()
        except Empty:
            return None

    def reply_command(self, result: str = "", error: str = "", thread: str = "") -> None:
        del result, error, thread
        self._push()

    def end_exchange(self) -> None:
        self._open = False

    def _push(self) -> None:
        if not self._script:
            return
        self._box.put(self._script.pop(0))


def _seat(pid: int, name: str, *, slot: str = "") -> _Script:
    return _Script(pid, name, [], slot=slot)


def _body_text(body: object) -> str:
    if isinstance(body, str):
        return body
    return json.dumps(body, ensure_ascii=False)


def test_one_process_asks_then_reads_then_asks_again() -> None:
    order: list[str] = []
    agent = _Script(41, "agent_loop", [])
    agent.activation.settings["tools"] = ["tools.read"]
    sink = CollectingEventSink()
    clerk = KernelRuntime(sink)
    clerk._items.extend(
        [
            ("agent_loop", agent),
            ("tools.read", _seat(20, "tools.read")),
        ]
    )
    calls = {"n": 0}

    def model_run(body: object, **_kwargs: object) -> str:
        calls["n"] += 1
        order.append(_body_text(body))
        if calls["n"] == 1:
            return "process start tools.read"
        return "file-answer"

    def run_command(line: str) -> dict[str, object] | str:
        order.append(line)
        if line.startswith("process start "):
            return {"pid": 20, "capability": "tools.read"}
        return "ok"

    clerk.drive.model.run = model_run
    clerk.drive.run_command = run_command
    assert clerk.serve(lines=["load message 41 -- hello", "exit"]) == 0
    assert calls["n"] == 2
    assert any(line == "process start tools.read" for line in order)
    assert agent.threads.first.program_counter == "done"
    assert agent.threads.first.registers["result"] == "file-answer"
    assert any(
        event.kind == "turn.completed" and event.data.get("result") == "file-answer"
        for event in sink.events
    )


def test_a_command_off_the_page_asks_again() -> None:
    agent = _Script(41, "agent_loop", [])
    sink = CollectingEventSink()
    clerk = KernelRuntime(sink)
    clerk._items.append(("agent_loop", agent))
    calls = {"n": 0}

    def model_run(body: object, **_kwargs: object) -> str:
        del body
        calls["n"] += 1
        if calls["n"] == 1:
            return "process start tools.missing\nprocess start tools.other"
        return "just-text"

    clerk.drive.model.run = model_run
    assert clerk.serve(lines=["load message 41 -- hello", "exit"]) == 0
    assert calls["n"] == 2
    assert agent.threads.first.registers["result"] == "just-text"
    assert any(
        event.kind == "turn.completed" and event.data.get("result") == "just-text"
        for event in sink.events
    )


def test_a_file_read_lends_the_model_to_the_other_process() -> None:
    order: list[str] = []
    guard = threading.Lock()
    reader = _Script(41, "agent_loop", [])
    reader.activation.settings["tools"] = ["tools.read"]
    other = _Script(42, "agent_loop", [])
    sink = CollectingEventSink()
    clerk = KernelRuntime(sink)
    clerk._items.extend(
        [
            ("agent_loop", reader),
            ("agent_loop", other),
            ("tools.read", _seat(20, "tools.read")),
        ]
    )

    def run_command(line: str) -> dict[str, object] | str:
        with guard:
            order.append(line)
        if line.startswith("process start "):
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                with guard:
                    if any(item == "model:sum" for item in order):
                        break
                time.sleep(0.01)
            time.sleep(0.15)
            with guard:
                order.append("tool-end")
            return {"pid": 20, "capability": "tools.read"}
        return "ok"

    def model_run(body: object, **_kwargs: object) -> str:
        text = _body_text(body)
        with guard:
            if "read the notes" in text:
                order.append("model:notes")
                which = order.count("model:notes")
            else:
                order.append("model:sum")
                which = 0
        if "read the notes" in text and which == 1:
            return "process start tools.read"
        if "read the notes" in text:
            return "file-answer"
        return "bee-answer"

    clerk.drive.model.run = model_run
    clerk.drive.run_command = run_command
    assert (
        clerk.serve(
            lines=[
                "load message 41 -- read the notes",
                "load message 42 -- what is one plus one",
                "exit",
            ]
        )
        == 0
    )
    with guard:
        found = list(order)
    first = found.index("model:notes")
    tool = next(index for index, line in enumerate(found) if line.startswith("process start "))
    bee = found.index("model:sum")
    ended = found.index("tool-end")
    second = found.index("model:notes", first + 1)
    assert first < tool < bee < ended < second
    results = [
        event.data.get("result")
        for event in sink.events
        if event.kind == "turn.completed"
    ]
    assert results.index("bee-answer") < results.index("file-answer")
    slots = [event.data.get("busy") for event in sink.events if event.kind == "model.slot"]
    assert True in slots
    assert False in slots


class _Multi(_Script):
    """One process that accepts a second turn and tags each line with its thread."""

    def __init__(self, pid: int, name: str) -> None:
        super().__init__(pid, name, [])
        self.accepts_threads = True
        self.scripts: dict[str, list[dict[str, str]]] = {}
        self._left: dict[str, list[dict[str, str]]] = {}

    def begin_exchange(
        self,
        message: dict,
        on_notice: object = None,
        *,
        wait: float | None = 0,
    ) -> bool:
        del on_notice, wait
        self._open = True
        thread = str(message.get("thread") or self.pid)
        self._left[thread] = [dict(item) for item in self.scripts.get(thread, [])]
        self._push_thread(thread)
        return True

    def reply_command(self, result: str = "", error: str = "", thread: str = "") -> None:
        del result, error
        self._push_thread(str(thread or self.pid))

    def _push_thread(self, thread: str) -> None:
        left = self._left.get(thread)
        if not left:
            return
        line = dict(left.pop(0))
        line.setdefault("thread", thread)
        self._box.put(line)


def test_a_second_message_to_a_threaded_process_is_a_new_task() -> None:
    started = threading.Event()
    release = threading.Event()
    agent = _Multi(76, "agent_loop")
    sink = CollectingEventSink()
    clerk = KernelRuntime(sink)
    clerk._items.append(("agent_loop", agent))

    def model_run(body: object, **_kwargs: object) -> str:
        text = _body_text(body)
        if "one" in text and "two" not in text:
            started.set()
            assert release.wait(3)
            return "first-done"
        return "second-done"

    clerk.drive.model.run = model_run
    worker = threading.Thread(
        target=lambda: clerk.serve(
            lines=[
                "load message 76 -- one",
                "load message 76 -- two",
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
            started_ids = [
                event.turn_id for event in sink.events if event.kind == "turn.started"
            ]
            if "76" in started_ids and "76.t1" in started_ids:
                break
            time.sleep(0.01)
        assert "76.t1" in [
            event.turn_id for event in sink.events if event.kind == "turn.started"
        ]
        assert not any(
            event.kind == "command.failed"
            and event.data.get("error", {}).get("message") == "process_busy"
            for event in sink.events
        )
        assert agent.threads.first.registers.get("question") == "one"
        sibling = agent.threads.get("76.t1")
        assert sibling is not None
        assert sibling.registers.get("question") == "two"
        release.set()
        worker.join(5)
        assert not worker.is_alive()
    finally:
        release.set()
        worker.join(5)
    assert any(
        event.kind == "turn.completed" and event.data.get("result") == "first-done"
        for event in sink.events
    )
    assert any(
        event.kind == "turn.completed" and event.data.get("result") == "second-done"
        for event in sink.events
    )


def test_a_tool_wait_lends_the_model_to_the_same_process() -> None:
    order: list[str] = []
    guard = threading.Lock()
    agent = _Multi(77, "agent_loop")
    agent.activation.settings["tools"] = ["tools.read"]
    sink = CollectingEventSink()
    clerk = KernelRuntime(sink)
    clerk._items.extend(
        [
            ("agent_loop", agent),
            ("tools.read", _seat(20, "tools.read")),
        ]
    )

    def run_command(line: str) -> dict[str, object] | str:
        with guard:
            order.append(line)
        if line.startswith("process start "):
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                with guard:
                    if any(item == "model:sum" for item in order):
                        break
                time.sleep(0.01)
            time.sleep(0.15)
            with guard:
                order.append("tool-end")
            return {"pid": 20, "capability": "tools.read"}
        return "ok"

    def model_run(body: object, **_kwargs: object) -> str:
        text = _body_text(body)
        with guard:
            if "read the notes" in text:
                order.append("model:notes")
                which = order.count("model:notes")
            else:
                order.append("model:sum")
                which = 0
        if "read the notes" in text and which == 1:
            return "process start tools.read"
        if "read the notes" in text:
            return "file-answer"
        return "bee-answer"

    clerk.drive.model.run = model_run
    clerk.drive.run_command = run_command
    assert (
        clerk.serve(
            lines=[
                "load message 77 -- read the notes",
                "load message 77 -- what is one plus one",
                "exit",
            ]
        )
        == 0
    )
    with guard:
        found = list(order)
    first = found.index("model:notes")
    tool = next(index for index, line in enumerate(found) if str(line).startswith("process start "))
    bee = found.index("model:sum")
    ended = found.index("tool-end")
    second = found.index("model:notes", first + 1)
    assert first < tool < bee < ended < second
    results = [
        event.data.get("result")
        for event in sink.events
        if event.kind == "turn.completed"
    ]
    assert results.index("bee-answer") < results.index("file-answer")


def test_a_second_message_to_a_busy_process_is_refused() -> None:
    started = threading.Event()
    release = threading.Event()
    agent = _Script(
        41,
        "agent_loop",
        [
            {"event": "command", "line": "model run -- first"},
            {"event": "result", "result": "first-done"},
        ],
    )
    sink = CollectingEventSink()
    clerk = KernelRuntime(sink)
    clerk._items.append(("agent_loop", agent))

    def model_run(body: object, **_kwargs: object) -> str:
        del body
        started.set()
        assert release.wait(3)
        return "first-done"

    clerk.drive.model.run = model_run
    worker = threading.Thread(
        target=lambda: clerk.serve(
            lines=[
                "load message 41 -- hello",
                "load message 41 -- again",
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
    assert any(
        event.kind == "turn.completed" and event.data.get("result") == "first-done"
        for event in sink.events
    )


def test_two_cores_run_together_and_waiting_task_takes_first_free_core() -> None:
    started: dict[int, threading.Event] = {
        0: threading.Event(),
        1: threading.Event(),
    }
    started_third = threading.Event()
    release = {0: threading.Event(), 1: threading.Event()}
    calls: list[tuple[int, str]] = []
    guard = threading.Lock()

    first = _Script(
        41,
        "agent_loop",
        [
            {"event": "command", "line": "model run -- first"},
            {"event": "result", "result": "first-done"},
        ],
    )
    second = _Script(
        42,
        "agent_loop",
        [
            {"event": "command", "line": "model run -- second"},
            {"event": "result", "result": "second-done"},
        ],
    )
    third = _Script(
        43,
        "agent_loop",
        [
            {"event": "command", "line": "model run -- third"},
            {"event": "result", "result": "third-done"},
        ],
    )
    sink = CollectingEventSink()
    clerk = KernelRuntime(sink)
    cores = Cores(2)
    clerk._drive = Drive(clerk, cores=cores)
    clerk._items.extend(
        [
            ("agent_loop", first),
            ("agent_loop", second),
            ("agent_loop", third),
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

    worker = threading.Thread(
        target=lambda: clerk.serve(
            lines=[
                "load message 41 -- first",
                "load message 42 -- second",
                "load message 43 -- third",
                "exit",
            ]
        ),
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

    assert calls[:2] in ([ (0, "first"), (1, "second") ], [ (1, "second"), (0, "first") ])
    assert (0, "third") in calls


def test_two_tool_threads_keep_their_own_registers(monkeypatch) -> None:
    written: list[tuple[str, str]] = []

    def remember(process: object, kind: str, content: str, state: str = "") -> None:
        del process, state
        written.append((kind, content))

    monkeypatch.setattr("kernel.command.process.listen._remember", remember)
    agent = _Script(41, "agent_loop", [])
    agent.activation.settings["tools"] = ["tools.read", "tools.grep"]
    sink = CollectingEventSink()
    clerk = KernelRuntime(sink)
    clerk._items.append(("agent_loop", agent))
    calls = {"n": 0}

    def model_run(body: object, **_kwargs: object) -> str:
        del body
        calls["n"] += 1
        if calls["n"] == 1:
            return "process start tools.read\nprocess start tools.grep"
        return "both-done"

    def run_command(line: str) -> str:
        if line.startswith("process start tools.read"):
            time.sleep(0.15)
            return "note"
        if line.startswith("process start tools.grep"):
            return "sunny"
        return "ok"

    clerk.drive.model.run = model_run
    clerk.drive.run_command = run_command
    assert clerk.serve(lines=["load message 41 -- read and weather", "exit"]) == 0
    reading = agent.threads.get("41.2")
    grepping = agent.threads.get("41.3")
    assert reading is not None and grepping is not None
    assert reading.registers["result"] == "note"
    assert reading.registers["command"] == "process start tools.read"
    assert grepping.registers["result"] == "sunny"
    assert grepping.registers["command"] == "process start tools.grep"
    assert [item for item in written if item[0] == "tool"] == [("tool", "sunny"), ("tool", "note")]
    assert any(
        event.kind == "turn.completed" and event.data.get("result") == "both-done"
        for event in sink.events
    )


def test_a_finished_turn_writes_rows_before_the_answer(monkeypatch) -> None:
    written: list[tuple[str, str]] = []

    def remember(process: object, kind: str, content: str) -> None:
        del process
        written.append((kind, content))

    monkeypatch.setattr("kernel.command.process.listen._remember", remember)
    agent = _Script(41, "agent_loop", [])
    drive = KernelRuntime(CollectingEventSink()).drive
    from kernel.scheduler.model_scheduler.drive import Turn

    turn = Turn(
        key="41",
        process=agent,
        message={},
        kind="message",
        body="hello",
        keep=True,
        line="load message 41 -- hello",
    )
    drive.turns[turn.key] = turn
    drive._finish(turn, result="answer", rows=[{"kind": "tool", "content": "note"}])
    assert written == [("tool", "note"), ("model", "answer")]


def _user_page(body: object) -> tuple[list[dict[str, str]], dict]:
    payload = json.loads(body) if isinstance(body, str) else body
    assert isinstance(payload, dict)
    messages = payload["messages"]
    page = json.loads(next(item["content"] for item in messages if item["role"] == "user"))
    return messages, page


def _memory_process(tmp_path: Path, pid: int):
    from kernel.process.declaration import ProcessDeclaration, ResourceClaim
    from kernel.process.ledger import ProcessLedger
    from kernel.process.process_creat.instances import CapabilityDefinition
    from kernel.process.reconcile import ProcessReconciler
    from kernel.process.resource_record import ProcessResourceBook
    from kernel.resource.lease import ResourceLeaseManager
    from kernel.resource.pool import ResourcePool

    pool = ResourcePool(ResourceLeaseManager())
    book = ProcessResourceBook(ProcessLedger(tmp_path / "ledger.json"))
    process = ProcessReconciler(pool, book).start(
        ProcessDeclaration(
            capability="agent_loop",
            resources=(ResourceClaim(kind="memory", identity={"scope": "chat"}),),
            settings={"tools": ["tools.read"]},
        ),
        definition=CapabilityDefinition(instance_id="agent_loop", module_paths=()),
        pid=pid,
    )
    return pool, process


def test_a_page_shows_only_the_named_rows(tmp_path: Path) -> None:
    from kernel.scheduler.access import keep_memory_system, memory_system, remember

    pool, process = _memory_process(tmp_path, 91)
    grants = process.activation.grants
    keep_memory_system(pool, grants, "你是助手", name="role")
    remember(pool, grants, "user", "上海今天下雨", "asked")
    remember(pool, grants, "model", "上海有雨", "answered")
    sink = CollectingEventSink()
    clerk = KernelRuntime(sink)
    clerk._items.append(("agent_loop", process))
    seen: list[object] = []

    def model_run(body: object, **_kwargs: object) -> str:
        seen.append(body)
        if len(seen) == 1:
            return "process start tools.read"
        return "查完了"

    def run_command(line: str) -> str:
        assert line == "process start tools.read"
        return "北京晴"

    clerk.drive.model.run = model_run
    clerk.drive.run_command = run_command
    assert clerk.serve(lines=["load message 91 -- 查北京天气", "exit"]) == 0
    first_messages, first_page = _user_page(seen[0])
    second_messages, second_page = _user_page(seen[1])
    assert first_messages[0] == {"role": "system", "content": memory_system(pool, grants)}
    assert [row["content"] for row in first_page["rows"]] == ["查北京天气"]
    assert all(row.get("kind") != "system" for row in first_page["rows"])
    assert isinstance(first_page["available"], int)
    assert [row["content"] for row in second_page["rows"]] == ["查北京天气", "北京晴"]
    assert "上海今天下雨" not in json.dumps(second_page["rows"], ensure_ascii=False)
    assert second_messages[0]["content"] == "你是助手"


def test_a_named_address_is_on_the_first_page(tmp_path: Path) -> None:
    from kernel.scheduler.access import remember

    pool, process = _memory_process(tmp_path, 92)
    grants = process.activation.grants
    remember(pool, grants, "user", "上海今天下雨", "asked")
    remember(pool, grants, "model", "上海有雨", "answered")
    sink = CollectingEventSink()
    clerk = KernelRuntime(sink)
    clerk._items.append(("agent_loop", process))
    seen: list[object] = []

    def model_run(body: object, **_kwargs: object) -> str:
        seen.append(body)
        return "对照完了"

    clerk.drive.model.run = model_run
    assert clerk.serve(lines=["load message 92 message/0-1 -- 对照一下北京", "exit"]) == 0
    _messages, page = _user_page(seen[0])
    assert [row["content"] for row in page["rows"]] == [
        "上海今天下雨",
        "上海有雨",
        "对照一下北京",
    ]
    assert isinstance(page["available"], int)


