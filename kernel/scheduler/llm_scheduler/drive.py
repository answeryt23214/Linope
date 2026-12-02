"""Move turns between the three lines and run the waits beside the model."""

from __future__ import annotations

import contextvars
import json
import threading
from dataclasses import dataclass, field
from queue import Empty, Queue
from typing import Any

from kernel.scheduler.model_scheduler.book import Book
from kernel.scheduler.model_scheduler.cores import Cores, get_cores


@dataclass
class Turn:
    """One user sentence talking to one process."""

    key: str
    process: Any
    message: dict[str, Any]
    kind: str
    body: Any
    keep: bool
    line: str
    request_id: str = ""
    sender: Any | None = None
    phase: str = "listen"
    pending: str = ""
    marked: bool = False
    worker: threading.Thread | None = None
    task: Any = None
    core: int | None = None
    helpers: list[str] = field(default_factory=list)
    react: bool = False
    halt: str | None = None
    tool_pids: dict[str, int] = field(default_factory=dict)
    offers: tuple[Any, ...] = ()
    page_seq: int = 0
    question_address: str = ""
    selector: str = ""
    written: list[str] = field(default_factory=list)


@dataclass
class Drive:
    """Step open turns for an explicit kernel runtime."""

    runtime: Any
    book: Book = field(default_factory=Book)
    cores: Cores = field(default_factory=get_cores)
    turns: dict[str, Turn] = field(default_factory=dict)
    mailbox: Queue[tuple[str, str, Any, str]] = field(default_factory=Queue)
    _seq: int = 0
    _announced: tuple[int, ...] = ()
    _parents: dict[str, str] = field(default_factory=dict)

    @property
    def model(self) -> Any:
        """Compatibility access to the first model core."""

        return self.cores.model

    def busy(self) -> bool:
        return bool(self.turns)

    def admit_load(
        self,
        process: Any,
        message: dict[str, Any],
        kind: str,
        body: Any,
        keep: bool,
        line: str,
    ) -> None:
        self._open(
            process,
            message,
            kind=kind,
            body=body,
            keep=keep,
            line=line,
            sender=None,
        )

    def admit_ask(self, sender: Any, receiver: Any, task: str, line: str) -> None:
        from kernel.command.process.listen import _maybe_relieve, _note, _pid_of, _remember

        _maybe_relieve(receiver)
        address = _remember(receiver, "user", task) or ""
        sender_id = str(_pid_of(sender))
        receiver_id = str(_pid_of(receiver))
        _note(sender, "with", receiver_id, "task")
        _note(receiver, "with", sender_id, "task")
        self._open(
            receiver,
            {
                "operation": "load",
                "kind": "message",
                "body": task,
                "pid": _pid_of(receiver),
                "address": address,
            },
            kind="message",
            body=task,
            keep=True,
            line=line,
            sender=sender,
        )

    def step(self) -> None:
        self._collect()
        self._grant()
        self._sync_announce()

    def _open(
        self,
        process: Any,
        message: dict[str, Any],
        *,
        kind: str,
        body: Any,
        keep: bool,
        line: str,
        sender: Any | None,
    ) -> None:
        from kernel.thread.task import ensure_threads, note_arrival

        self._seq += 1
        table = ensure_threads(process)
        leader = table.first
        if leader.id in self.turns:
            task = table.open_turn(
                {"question": body} if isinstance(body, str) and body else None
            )
        else:
            task = note_arrival(process, body)
        message = dict(message)
        message["turn_id"] = task.id
        message["thread"] = task.id
        turn = Turn(
            key=task.id,
            process=process,
            message=message,
            kind=kind,
            body=body,
            keep=keep,
            line=line,
            request_id=_request_id(self.runtime),
            sender=sender,
            task=task,
            question_address=str(message.get("address") or ""),
            selector=str(message.get("selector") or ""),
        )
        self._emit("turn.started", {"kind": kind, "line": line}, turn=turn)
        self._mark(turn)
        self.turns[turn.key] = turn
        if not _react_process(process):
            self._finish(turn, error="The scheduler does not run commands this process hands back")
            return
        turn.react = True
        turn.keep = False
        try:
            self._ensure_model(turn)
        except Exception as exc:
            self._finish(turn, error=str(exc) or type(exc).__name__)
            return
        turn.phase = "want"
        if self.book.state(turn.key) != "ready":
            self.book.admit(turn.key)

    def _mark(self, turn: Turn) -> None:
        others = [item for item in self.turns.values() if item is not turn]
        if not others:
            return
        turn.marked = True
        for item in others:
            item.marked = True

    def _collect(self) -> None:
        while True:
            try:
                key, kind, payload, error = self.mailbox.get_nowait()
            except Empty:
                return
            turn = self.turns.get(key)
            if turn is None:
                parent_key = self._parents.get(key)
                parent = None if parent_key is None else self.turns.get(parent_key)
                if parent is None:
                    continue
                self._after_sibling(parent, key, payload, error)
                continue
            turn.worker = None
            if kind == "model":
                self._after_model(turn, payload, error)
                continue
            if kind == "io":
                self._after_tool(turn, payload, error)

    def _begin_io(self, turn: Turn, line: str) -> None:
        from kernel.command.process.listen import _note

        self.book.begin_wait(turn.key)
        turn.core = None
        turn.phase = "wait"
        if turn.task is not None:
            turn.task.move("wait_tool", command=line)
        counterpart, way = _wait_target(line)
        _note(turn.process, "with", counterpart, way)
        self._start(turn, "io", line)

    def _grant(self) -> None:
        while True:
            free = self.cores.free_ids(self.book)
            if not free:
                return
            key = next(
                (
                    item
                    for item in self.book.ready_keys()
                    if (turn := self.turns.get(item)) is not None
                    and turn.phase == "want"
                ),
                None,
            )
            if key is None:
                return
            turn = self.turns[key]
            core = free[0]
            if self.book.grant(core, key) is None:
                return
            turn.core = core
            turn.phase = "using"
            if turn.task is not None:
                turn.task.move("using_model")
            self._note_model(turn)
            try:
                self._arm_page(turn)
            except Exception as exc:
                self._finish(turn, error=str(exc) or type(exc).__name__)
                continue
            self._start_model(turn)

    def _note_model(self, turn: Turn) -> None:
        from kernel.command.process.listen import _note

        _note(turn.process, "self")
        self._emit("process.activity", {"activity": "working"}, turn=turn)

    def _start(self, turn: Turn, kind: str, line: str) -> None:
        self._start_key(turn.key, kind, line, owner=turn)

    def _start_model(self, turn: Turn) -> None:
        from kernel.command.process.listen import _notice_handler

        if turn.core is None:
            raise RuntimeError("model_core_not_assigned")
        model = self.cores.model_for(turn.core)
        context = contextvars.copy_context()
        notice = _notice_handler(self.runtime, turn.process)

        def on_notice(payload: Any) -> None:
            if isinstance(payload, dict):
                payload = dict(payload)
                payload.setdefault("turn_id", turn.key)
                if turn.request_id:
                    payload.setdefault("request_id", turn.request_id)
            notice(payload)

        def work() -> None:
            error = ""
            result: Any = None
            try:
                body = _model_body(turn.pending)
                result = model.run(
                    body,
                    on_notice=on_notice,
                )
            except Exception as exc:
                error = str(exc) or type(exc).__name__
            self.mailbox.put((turn.key, "model", result, error))

        thread = threading.Thread(
            target=lambda: context.run(work),
            name=turn.key,
            daemon=True,
        )
        turn.worker = thread
        thread.start()

    def _start_key(self, key: str, kind: str, line: str, owner: Turn | None = None) -> None:
        context = contextvars.copy_context()

        def work() -> None:
            error = ""
            result = ""
            try:
                result = self.run_command(line)
            except Exception as exc:
                error = str(exc) or type(exc).__name__
            self.mailbox.put((key, kind, result, error))

        thread = threading.Thread(target=lambda: context.run(work), name=key, daemon=True)
        if owner is not None:
            owner.worker = thread
        thread.start()

    def run_command(self, line: str) -> Any:
        from kernel.command.process.clerk import execute_line

        return execute_line(line, self.runtime)


    def _finish(self, turn: Turn, result: Any = None, error: str = "", rows: Any = None) -> None:
        from kernel.command.process.listen import (
            _keep_output,
            _keep_rows,
            _note,
            _output_text,
            _pid_of,
            _remember,
        )

        if turn.key not in self.turns:
            return
        if turn.task is not None:
            turn.task.move("done")
        others = [
            item
            for item in self.turns.values()
            if item is not turn and item.process is turn.process
        ]
        self.book.finish(turn.key)
        turn.core = None
        if not others and getattr(turn.process, "is_alive", False):
            _note(turn.process, "sleeping")
            self._emit("process.activity", {"activity": "sleeping"}, turn=turn)
        if turn.sender is not None and getattr(turn.sender, "is_alive", False):
            sender_busy = any(
                item is not turn
                and (item.process is turn.sender or item.sender is turn.sender)
                for item in self.turns.values()
            )
            if not sender_busy:
                _note(turn.sender, "sleeping")
        self.turns.pop(turn.key, None)
        if error:
            self._emit(
                "turn.completed",
                {"error": {"code": "turn_failed", "message": error}},
                turn=turn,
            )
        else:
            if turn.keep:
                _keep_rows(turn.process, rows)
                _keep_output(turn.process, turn.kind, turn.body, result)
            if turn.sender is not None:
                _remember(turn.sender, "other", _output_text(result))
            self._emit("turn.completed", {"result": result}, turn=turn)
        closer = getattr(self.runtime, "close_once", None)
        if closer is not None and turn.line:
            closer(turn.line)

    def _ensure_model(self, turn: Turn) -> None:
        settings = getattr(getattr(turn.process, "activation", None), "settings", None) or {}
        name = str(settings.get("model") or "").strip()
        if not name:
            return
        info = self.cores.info()
        if info.get("configured") and str(info.get("capability") or "") == name:
            return
        self.cores.use(
            name,
            (),
            env_file=str(getattr(self.runtime, "_env_file", "") or ""),
        )

    def _arm_page(self, turn: Turn) -> None:
        from kernel.communication.page import catalog_offers, load_program_table, model_page
        from kernel.hypermedia.memory_page import page_document
        from kernel.resource.memory.footprint import context_limit_for, footprint
        from kernel.scheduler.access import address_scope, memory_system, page_messages, prompt_budget

        turn.page_seq += 1
        settings = getattr(getattr(turn.process, "activation", None), "settings", None) or {}
        names = settings.get("tools") or []
        if not isinstance(names, list):
            names = []
        offers = catalog_offers(
            [str(item) for item in names],
            load_program_table(),
            turn.tool_pids,
        )
        turn.offers = offers
        grants = getattr(getattr(turn.process, "activation", None), "grants", ()) or ()
        pool = getattr(turn.process, "_pool", None)
        rows = _page_rows(turn, pool, grants)
        scope = address_scope(grants) if grants else ""
        state = str(rows[-1].get("state") or "asked") if rows else "asked"
        document = page_document(model_page(
            rows,
            scope=scope,
            seq=turn.page_seq,
            commands=tuple(offers),
            state=state,
        ))
        card = getattr(self.cores.model, "card", None)
        raw_limit = int(getattr(card, "context_limit", 0) or 0)
        limit = context_limit_for(raw_limit)
        system = memory_system(pool, grants) if pool is not None else ""
        size = footprint(
            context_limit=limit,
            system=system,
            action=json.dumps(document, ensure_ascii=False),
        )
        document["available"] = size.available
        prompt_budget(pool, grants, document, raw_limit)
        messages = page_messages(pool, grants, document)
        body = json.dumps({"messages": messages}, ensure_ascii=False)
        turn.pending = f"model run -- {body}"

    def _after_model(self, turn: Turn, result: Any, error: str) -> None:
        from kernel.communication.page import read_model_reply

        if error:
            self._stop_react(turn, error, failed=True)
            return
        reason, text = _reply_text(result)
        if reason in {"aborted", "error"}:
            self._stop_react(turn, text or reason, failed=True)
            return
        action, payload = read_model_reply(text, tuple(turn.offers))
        if action == "answer":
            self._stop_react(turn, "" if payload is None else str(payload), failed=False)
            return
        if action == "reject":
            note = json.dumps(payload, ensure_ascii=False)
            self._remember_step(turn, "model", note, "rejected")
            if turn.task is not None:
                turn.task.land(note, "ask_model", command="")
            self._arm_page(turn)
            turn.phase = "using"
            if turn.task is not None:
                turn.task.move("using_model")
            self._start_model(turn)
            return
        commands = [str(item) for item in payload] if isinstance(payload, list) else [str(payload)]
        if len(commands) == 1:
            line = commands[0]
            if turn.task is not None:
                turn.task.land(text, "wait_tool", command=line)
            self._begin_io(turn, line)
            return
        self._start_siblings(turn, commands)

    def _start_siblings(self, turn: Turn, commands: list[str]) -> None:
        """One thread per command. The core stays free until the last one writes."""

        from kernel.command.process.listen import _note
        from kernel.thread.task import ensure_threads

        table = ensure_threads(turn.process)
        self.book.begin_wait(turn.key)
        turn.core = None
        turn.phase = "wait"
        if turn.task is not None:
            turn.task.move("wait_helpers")
        for line in commands:
            child = table.open(registers={"command": line}, program_counter="wait_tool")
            turn.helpers.append(child.id)
            self._parents[child.id] = turn.key
            counterpart, way = _wait_target(line)
            _note(turn.process, "with", counterpart, way)
            self._start_key(child.id, "io", line)

    def _after_sibling(self, turn: Turn, task_id: str, result: Any, error: str) -> None:
        """Write one finished tool as soon as it ends. Ask again after the last."""

        from kernel.thread.task import ensure_threads

        text = error or _step_text(result)
        child = ensure_threads(turn.process).get(task_id)
        if child is not None:
            if error:
                child.land(text, "done", error=text)
            else:
                child.land(text, "done")
        if not error:
            self._capture_pids(turn, result)
        self._remember_step(turn, "tool", text, "resulted")
        ended = None if error else _explicit_end(result)
        if ended is not None:
            turn.halt = ended
        self._parents.pop(task_id, None)
        turn.helpers = [item for item in turn.helpers if item != task_id]
        if turn.helpers:
            return
        if turn.halt is not None:
            self._stop_react(turn, turn.halt, failed=False)
            return
        if self.book.known(turn.key):
            self.book.finish_wait(turn.key)
        turn.core = None
        if turn.task is not None:
            turn.task.land(text, "ask_model", command="")
        turn.phase = "want"
        if self.book.state(turn.key) != "ready":
            self.book.admit(turn.key)

    def _after_tool(self, turn: Turn, result: Any, error: str) -> None:
        if error:
            self._stop_react(turn, error, failed=True)
            return
        self._capture_pids(turn, result)
        text = _step_text(result)
        ended = _explicit_end(result)
        self._remember_step(turn, "tool", text, "resulted")
        if ended is not None:
            self._stop_react(turn, ended, failed=False)
            return
        if self.book.known(turn.key):
            self.book.finish_wait(turn.key)
        turn.core = None
        if turn.task is not None:
            turn.task.land(text, "ask_model", command="")
        turn.phase = "want"
        if self.book.state(turn.key) != "ready":
            self.book.admit(turn.key)

    def _stop_react(self, turn: Turn, text: str, *, failed: bool) -> None:
        if turn.task is not None:
            if failed:
                turn.task.land(text, "done", error=text)
            else:
                turn.task.land(text, "done")
        if not failed:
            self._remember_step(turn, "model", text, "answered")
        if failed:
            self._finish(turn, error=text)
            return
        self._finish(turn, result=text)

    def _remember_step(self, turn: Turn, kind: str, content: str, state: str) -> None:
        from kernel.command.process.listen import _remember

        address = _remember(turn.process, kind, content, state) or ""
        if address:
            turn.written.append(address)

    def _capture_pids(self, turn: Turn, result: Any) -> None:
        for row in _process_rows(result):
            pid = row.get("pid")
            name = str(row.get("capability") or "")
            if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 and name:
                turn.tool_pids[name] = pid

    def _sync_announce(self) -> None:
        busy_cores = tuple(sorted(self.book.using_cores()))
        if busy_cores == self._announced:
            return
        self._announced = busy_cores
        self._emit(
            "model.slot",
            {
                "busy": bool(busy_cores),
                "core": busy_cores[0] if len(busy_cores) == 1 else None,
                "busy_cores": list(busy_cores),
                "count": self.cores.count,
                "cores": self.cores.count,
            },
        )

    def _emit(self, kind: str, data: dict[str, Any], *, turn: Turn | None = None) -> None:
        from kernel.command.process.listen import _pid_of

        emitter = getattr(self.runtime, "emit", None)
        if not callable(emitter):
            return
        emitter(
            kind,
            data,
            request_id="" if turn is None else turn.request_id,
            turn_id="" if turn is None else turn.key,
            pid=None if turn is None else _pid_of(turn.process),
        )


def _page_rows(turn: Turn, pool: Any, grants: Any) -> list[dict[str, Any]]:
    """The rows this turn already named. Older memory stays where it was stored."""

    from kernel.scheduler.access import memory_contents

    rows: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(item: dict[str, Any]) -> None:
        if item.get("real") == "system" or item.get("kind") == "system":
            return
        key = str(item.get("address") or item.get("real") or "")
        if key and key in seen:
            return
        if key:
            seen.add(key)
        rows.append(item)

    def read(selector: str) -> None:
        if not selector or pool is None:
            return
        found = memory_contents(pool, grants, selector)
        for item in (found or {}).get("items") or []:
            if isinstance(item, dict):
                add(item)

    read(turn.selector)
    if turn.question_address:
        read(turn.question_address)
    else:
        question = turn.body if isinstance(turn.body, str) else _output_text(turn.body)
        if question:
            add({"kind": "user", "content": question, "state": "asked"})
    for address in turn.written:
        read(address)
    return rows


def _request_id(runtime: Any) -> str:
    reader = getattr(runtime, "current_request_id", None)
    if not callable(reader):
        return ""
    return str(reader() or "")


def _react_process(process: Any) -> bool:
    """The conversation process. Its task counter is the turn."""

    activation = getattr(process, "activation", None)
    definition = getattr(activation, "definition", None)
    return str(getattr(definition, "instance_id", "") or "") == "agent_loop"


def _reply_text(result: Any) -> tuple[str, str]:
    from capability.model.model_runtime.blocks import turn_from_payload

    if isinstance(result, dict):
        turn = turn_from_payload(result)
        if turn is not None:
            return turn.finish_reason or "", turn.text()
        if result.get("pointer"):
            return "", json.dumps(result, ensure_ascii=False)
    if isinstance(result, str):
        stripped = result.strip()
        if stripped.startswith("{"):
            try:
                payload = json.loads(stripped)
            except json.JSONDecodeError:
                payload = None
            if isinstance(payload, dict):
                turn = turn_from_payload(payload)
                if turn is not None:
                    return turn.finish_reason or "", turn.text()
        return "", result
    if result is None:
        return "", ""
    return "", _output_text(result)


def _explicit_end(content: Any) -> str | None:
    raw = content
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else None
        except json.JSONDecodeError:
            return None
    if not isinstance(raw, dict) or raw.get("end") is not True:
        return None
    text = raw.get("text")
    return "" if text is None else str(text)


def _process_rows(result: Any) -> list[dict[str, Any]]:
    if isinstance(result, dict):
        if "pid" in result:
            return [result]
        rows = result.get("processes")
        if isinstance(rows, list):
            return [item for item in rows if isinstance(item, dict)]
        return []
    processes = getattr(result, "processes", None)
    if not callable(processes):
        return []
    found: list[dict[str, Any]] = []
    for item in processes():
        pid = getattr(item, "pid", None)
        activation = getattr(item, "activation", None)
        definition = getattr(activation, "definition", None)
        name = str(
            getattr(definition, "instance_id", "")
            or getattr(item, "capability", "")
            or ""
        )
        if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 and name:
            found.append({"pid": pid, "capability": name})
    return found


def _step_text(result: Any) -> str:
    rows = _process_rows(result)
    if rows:
        return json.dumps({"processes": rows}, ensure_ascii=False)
    return _output_text(result)


def _output_text(result: Any) -> str:
    if isinstance(result, str):
        return result
    try:
        return json.dumps(result, ensure_ascii=False)
    except TypeError:
        return str(result)


def is_model_process(process: Any) -> bool:
    """Compatibility predicate; models are no longer capability processes."""

    del process
    return False


def _model_body(line: str) -> Any:
    _head, separator, body = str(line).partition(" -- ")
    if not separator:
        raise ValueError("usage: model run -- <body>")
    raw = body.strip()
    if raw.startswith(("{", "[")):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return body
    return body


def _wait_target(line: str) -> tuple[str, str]:
    from kernel.command.convention import UsageError
    from kernel.command.process.listen import parse_line

    try:
        parsed = parse_line(line)
    except UsageError:
        return "", "io"
    if parsed[0] == "load" and parsed[1] == "tool":
        return str(parsed[3]), "tool"
    if parsed[0] == "load":
        return str(parsed[3]), "io"
    return "", "io"

