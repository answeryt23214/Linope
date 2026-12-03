"""Queue turns for model cores and ask once."""

from __future__ import annotations

import contextvars
import json
import threading
from dataclasses import dataclass, field
from queue import Empty, Queue
from typing import Any

from kernel.scheduler.model_core.book import Book
from kernel.scheduler.model_core.cores import Cores, get_cores


@dataclass
class Turn:
    """One user sentence talking to one process."""

    key: str
    process: Any
    message: dict[str, Any]
    kind: str
    body: Any
    line: str
    request_id: str = ""
    sender: Any | None = None
    phase: str = "listen"
    worker: threading.Thread | None = None
    task: Any = None
    core: int | None = None


@dataclass
class Drive:
    """Step open turns for an explicit kernel runtime."""

    runtime: Any
    book: Book = field(default_factory=Book)
    cores: Cores = field(default_factory=get_cores)
    turns: dict[str, Turn] = field(default_factory=dict)
    mailbox: Queue[tuple[str, str, Any, str]] = field(default_factory=Queue)
    _announced: tuple[int, ...] = ()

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
        del keep
        self._open(
            process,
            message,
            kind=kind,
            body=body,
            line=line,
            sender=None,
        )

    def admit_ask(self, sender: Any, receiver: Any, task: str, line: str) -> bool:
        """Open a model turn when the receiver names a model.

        Returns false when the receiver has no model. The task is not run here.
        """

        from kernel.command.process.listen import (
            _maybe_relieve,
            _note,
            _pid_of,
            _remember,
        )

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
            line=line,
            sender=sender,
        )
        return True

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
        line: str,
        sender: Any | None,
    ) -> None:
        from kernel.thread.task import ensure_threads, note_arrival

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
            line=line,
            request_id=_request_id(self.runtime),
            sender=sender,
            task=task,
        )
        self.turns[turn.key] = turn
        turn.phase = "want"
        if self.book.state(turn.key) != "ready":
            self.book.admit(turn.key)

    def _collect(self) -> None:
        while True:
            try:
                key, kind, payload, error = self.mailbox.get_nowait()
            except Empty:
                return
            turn = self.turns.get(key)
            if turn is None or kind != "model":
                continue
            turn.worker = None
            if error:
                self._finish(turn, error=error)
                continue
            self._finish(turn, result=payload)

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
                self._start_model(turn)
            except Exception as exc:
                self._finish(turn, error=str(exc) or type(exc).__name__)

    def _note_model(self, turn: Turn) -> None:
        from kernel.command.process.listen import _note

        _note(turn.process, "self")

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
                result = model.run(
                    _model_body(turn.body),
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

    def _finish(self, turn: Turn, result: Any = None, error: str = "") -> None:
        from kernel.command.process.listen import _note

        if turn.key not in self.turns:
            return
        text = error or _reply_text(result)
        if turn.task is not None:
            if error:
                turn.task.land(text, "done", error=text)
            else:
                turn.task.land(text, "done")
        others = [
            item
            for item in self.turns.values()
            if item is not turn and item.process is turn.process
        ]
        self.book.finish(turn.key)
        turn.core = None
        if not others and getattr(turn.process, "is_alive", False):
            _note(turn.process, "sleeping")
        if turn.sender is not None and getattr(turn.sender, "is_alive", False):
            sender_busy = any(
                item is not turn
                and (item.process is turn.sender or item.sender is turn.sender)
                for item in self.turns.values()
            )
            if not sender_busy:
                _note(turn.sender, "sleeping")
        self.turns.pop(turn.key, None)
        closer = getattr(self.runtime, "close_once", None)
        if closer is not None and turn.line:
            closer(turn.line)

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


def _request_id(runtime: Any) -> str:
    reader = getattr(runtime, "current_request_id", None)
    if not callable(reader):
        return ""
    return str(reader() or "")


def _reply_text(result: Any) -> str:
    if isinstance(result, str):
        return result
    if result is None:
        return ""
    try:
        return json.dumps(result, ensure_ascii=False)
    except TypeError:
        return str(result)


def is_model_process(process: Any) -> bool:
    """Compatibility predicate; models are no longer capability processes."""

    del process
    return False


def _model_body(body: Any) -> Any:
    if not isinstance(body, str):
        return body
    raw = body.strip()
    if raw.startswith(("{", "[")):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return body
    return body
