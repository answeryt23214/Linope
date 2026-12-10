"""Forward a process request to the capability package it already loaded.

The process calls ``create_adapter()`` with no arguments. This module then
calls ``load`` on that package. Card files, message shape, tool arguments,
and compression functions stay in their own packages.
"""

from __future__ import annotations

import asyncio
import gc
import inspect
import sys
import types
from pathlib import Path
from typing import Any


_CAPABILITY_ROOT = Path(__file__).resolve().parent
_SELF_PATH = Path(__file__).resolve()
_LOAD = "load"


class ProcessAdapter:
    """One process-wide forwarder. It does not interpret provider cards."""

    sync_thread_safe = False

    def __init__(self, modules: list[Any]) -> None:
        self._modules = modules
        self._settings: dict[str, Any] = {}
        self._resource_params: dict[str, dict[str, Any]] = {}
        self._room: Any = None
        self._loader = _find_load(modules)
        self._async_loader = _find_async_load(modules)

    @property
    def is_async(self) -> bool:
        """Whether the loaded capability exposes an async loader."""
        return self._async_loader is not None

    def initialize(self, resource_context: Any, room: Any = None) -> None:
        self._settings = _settings(resource_context)
        self._resource_params = _resource_params(resource_context)
        self._room = room
        if room is not None:
            bind_room(room)

    def handle(self, request: dict[str, Any]) -> Any:
        operation = request.get("operation")
        if operation != _LOAD:
            raise ValueError(f"A capability process only accepts load, got {operation!r}")
        kind = request.get("kind")
        if not isinstance(kind, str) or not kind:
            raise ValueError("load must include a resource kind")
        loader = self._loader
        if loader is None:
            raise LookupError("This process has no load")
        return loader(kind, request.get("body"), self._params_for(kind))

    async def handle_async(self, request: dict[str, Any]) -> Any:
        """Handle an async loader directly or bridge a legacy sync loader."""
        loader = self._async_loader
        if loader is None:
            return self.handle(request)
        operation = request.get("operation")
        if operation != _LOAD:
            raise ValueError(f"A capability process only accepts load, got {operation!r}")
        kind = request.get("kind")
        if not isinstance(kind, str) or not kind:
            raise ValueError("load must include a resource kind")
        result = loader(kind, request.get("body"), self._params_for(kind))
        return await result if inspect.isawaitable(result) else result

    def _params_for(self, kind: str) -> dict[str, Any]:
        """Keep each resource kind's parameters with that kind.

        A tool plugin only receives parameters declared on its tool resource.
        Sandbox mode and scope stay in the process room, so a new sandbox
        parameter cannot leak into a tool function signature.
        """

        if kind == "tool":
            return dict(self._resource_params.get("tool") or {})
        params = dict(self._settings)
        params.update(self._resource_params.get(kind) or {})
        return params

    def shutdown(self) -> None:
        if self._room is not None:
            bind_room(None)
            self._room = None


def create_adapter(modules: list[Any] | None = None) -> ProcessAdapter:
    """Build the forwarder from the modules this process just loaded."""
    chosen = list(modules) if modules is not None else _loaded_plugin_modules()
    return ProcessAdapter(chosen)


def _settings(resource_context: Any) -> dict[str, Any]:
    raw = getattr(resource_context, "settings", None) or {}
    params = dict(raw) if isinstance(raw, dict) else {}
    declared_model = params.pop("id", None)
    params.pop("provider", None)
    if declared_model and "model" not in params:
        params["model"] = declared_model
    return params


def _resource_params(resource_context: Any) -> dict[str, dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for grant in getattr(resource_context, "grants", ()) or ():
        incoming = getattr(grant, "call_params", None) or {}
        if not isinstance(incoming, dict):
            continue
        kind = _kind_name(getattr(grant, "kind", ""))
        if not kind:
            continue
        grouped.setdefault(kind, {}).update(incoming)
    return grouped


def _kind_name(kind: object) -> str:
    return str(getattr(kind, "value", kind) or "")


def _find_load(modules: list[Any]) -> Any | None:
    for module in modules:
        loader = getattr(module, "load", None)
        if inspect.isfunction(loader):
            return loader
    return None


def _find_async_load(modules: list[Any]) -> Any | None:
    for module in modules:
        loader = getattr(module, "load_async", None)
        if inspect.iscoroutinefunction(loader):
            return loader
    return None


def _loaded_plugin_modules() -> list[Any]:
    """Find capability modules the process already loaded.

    The process loads plugin files without registering them in ``sys.modules``.
    Their module objects are still alive, and the file path is enough to tell
    them apart from this adapter.
    """
    gc.collect()
    found: list[Any] = []
    seen: set[str] = set()
    for module in (*sys.modules.values(), *gc.get_objects()):
        if not isinstance(module, types.ModuleType):
            continue
        path = _module_path(module)
        if path is None or path in seen:
            continue
        seen.add(path)
        found.append(module)
    found.sort(key=lambda module: _module_path(module) or "")
    return found


def _module_path(module: Any) -> str | None:
    raw = getattr(module, "__file__", None)
    if not raw:
        return None
    path = Path(raw).resolve()
    if path == _SELF_PATH:
        return None
    if path.name.startswith("test_"):
        return None
    if "tests" in path.parts:
        return None
    try:
        path.relative_to(_CAPABILITY_ROOT)
    except ValueError:
        return None
    name = getattr(module, "__name__", "")
    if name.startswith("capability."):
        return None
    return str(path)


# Capability-side data and transport. Kernel state lives exclusively in Rust.
from dataclasses import dataclass, field
from enum import StrEnum
from types import SimpleNamespace
from contextvars import ContextVar
import json
import os
import queue
import threading
import uuid

class ResourceKind(StrEnum):
    MEMORY = 'memory'
    TOOL = 'tool'
    SANDBOX = 'sandbox'
    NETWORK = 'network'

@dataclass(frozen=True)
class ResourceClaim:
    kind: str
    identity: dict[str, Any] = field(default_factory=dict)
    call_params: dict[str, Any] = field(default_factory=dict)

@dataclass(frozen=True)
class ProcessDeclaration:
    capability: str
    resources: tuple[ResourceClaim, ...] = ()
    settings: dict[str, Any] = field(default_factory=dict)

_room = None
_session = None
_step = ContextVar('capability_step', default={})

def bind_room(room):
    global _room
    _room = room

def current_room():
    return _room

def repo_root() -> Path:
    return Path(os.environ.get('LINOPE_ROOT') or Path(__file__).resolve().parent.parent)

def kernel_call(operation: str, arguments: dict[str, Any] | None = None):
    call = {'operation': operation, 'arguments': arguments or {}}
    if _session is not None:
        return _session.call({'call': call})
    import subprocess
    from connection.transport.kernel_session import kernel_command
    completed = subprocess.run(
        [*kernel_command(), 'call', '--', json.dumps(call, ensure_ascii=False)],
        capture_output=True, text=True, encoding='utf-8', cwd=repo_root(),
        env={**os.environ, 'LINOPE_ROOT': str(repo_root())},
    )
    try:
        result = json.loads(completed.stdout)
    except (ValueError, TypeError) as error:
        raise RuntimeError(completed.stderr.strip() or 'native kernel returned no result') from error
    if not result.get('ok'):
        error = result.get('error') or {}
        raise ValueError(str(error.get('message') or 'native kernel call failed'))
    return result.get('value')

def parse_selector(selector, allowed):
    return [tuple(item) for item in kernel_call('memory.parse_selector', {'selector': selector, 'allowed': list(allowed)})]

CLASSES = ('system', 'message', 'task', 'artifact')

def parse_resource_uri(value):
    return kernel_call('hypermedia.parse_uri', {'uri': value})

def _pointer_payload(text):
    return kernel_call('communication.syntax', {'text': text}).get('pointer')

def _looks_like_command(text):
    return bool(kernel_call('communication.syntax', {'text': text}).get('command'))

def emit_notice(payload):
    if _session is not None:
        context = _step.get()
        _session.write({'event': 'notice', 'pid': _session.pid, 'thread': context.get('thread', str(_session.pid)), 'turn_id': context.get('turn_id', ''), 'notice': payload})

class _FileProxy:
    def resolve(self, path, *, write, base=None):
        return Path(kernel_call('file.resolve', {'path': str(path), 'write': write, 'base': str(base) if base is not None else None}))
    def read_text(self, path, *, base=None):
        return kernel_call('file.read_text', {'path': str(path), 'base': str(base) if base is not None else None})
    def write_text(self, path, content, *, base=None):
        return Path(kernel_call('file.write_text', {'path': str(path), 'content': content, 'base': str(base) if base is not None else None}))

class _IdentityProxy:
    def __init__(self, payload):
        self.__dict__.update(payload)
    def resolve_secret(self, name):
        return kernel_call('identity.resolve_secret', {'name': name})

class _ComputeProxy:
    def prepare(self, argv, *, cwd, timeout_seconds):
        return SimpleNamespace(**kernel_call('compute.prepare', {'argv': list(argv), 'cwd': str(cwd), 'timeout_seconds': timeout_seconds}))
    def run(self, argv, *, cwd, timeout_seconds):
        result = kernel_call('compute.run', {'argv': list(argv), 'cwd': str(cwd), 'timeout_seconds': timeout_seconds})
        return SimpleNamespace(**result['completed']), SimpleNamespace(**result['permit'])

class RoomProxy:
    _native = True
    def __init__(self, payload):
        self.shell = SimpleNamespace(**payload['shell'])
        self.policy = SimpleNamespace(**payload.get('policy', {}))
        self.filesystem = SimpleNamespace(**payload['filesystem'])
        self.identity = _IdentityProxy(payload['identity'])
        self.compute = _ComputeProxy()
        self.file_io = _FileProxy()
        self.lifecycle = SimpleNamespace(**payload.get('lifecycle', {}))

class PipeSession:
    """One pipe reader routes requests and correlated reverse-call replies."""
    def __init__(self, modules, incoming=None, outgoing=None):
        self.modules = modules
        self.incoming = incoming or sys.stdin
        self.outgoing = outgoing or sys.stdout
        self.requests = queue.Queue()
        self.pending = {}
        self.lock = threading.Lock()
        self.write_lock = threading.Lock()
        self.closed = False
        self.pid = 0
    def write(self, frame):
        with self.write_lock:
            self.outgoing.write(json.dumps(frame, ensure_ascii=False) + '\n')
            self.outgoing.flush()
    def call(self, payload):
        ident = uuid.uuid4().hex
        reply_queue = queue.Queue()
        with self.lock:
            if self.closed:
                raise RuntimeError('The kernel closed the command door')
            self.pending[ident] = reply_queue
        try:
            context = _step.get()
            self.write({'event': 'command', **payload, 'call_id': ident, 'thread': context.get('thread', str(self.pid))})
            reply = reply_queue.get()
            if reply.get('error'):
                error_type = {'ValueError': ValueError, 'PermissionError': PermissionError,
                              'FileNotFoundError': FileNotFoundError, 'KeyError': KeyError,
                              'LookupError': LookupError, 'TypeError': TypeError}.get(reply.get('error_type'), RuntimeError)
                raise error_type(str(reply['error']))
            return reply.get('result')
        finally:
            with self.lock:
                self.pending.pop(ident, None)
    def read(self):
        try:
            for raw in self.incoming:
                if not raw.strip():
                    continue
                try:
                    frame = json.loads(raw)
                    if not isinstance(frame, dict):
                        raise ValueError('The request must be one record')
                except ValueError as error:
                    self.write({'event': 'error', 'error_type': type(error).__name__, 'error': str(error)})
                    continue
                if frame.get('event') == 'command_result':
                    with self.lock:
                        target = self.pending.get(frame.get('call_id'))
                        if target is None and len(self.pending) == 1 and 'call_id' not in frame:
                            target = next(iter(self.pending.values()))
                        if target is not None:
                            target.put(frame)
                else:
                    self.requests.put(frame)
        finally:
            with self.lock:
                self.closed = True
                for target in self.pending.values():
                    target.put({'error': 'The kernel closed the command door'})
            self.requests.put(None)
    def serve(self):
        global _session
        for stream in (self.incoming, self.outgoing):
            if hasattr(stream, 'reconfigure'):
                stream.reconfigure(encoding='utf-8')
        first = self.incoming.readline()
        if not first:
            return
        adapter = None
        try:
            activation = json.loads(first).get('activation')
            if not isinstance(activation, dict):
                raise ValueError('The startup message does not name this capability')
            self.pid = int(activation['pid'])
            os.environ['LINOPE_PID'] = str(self.pid)
            room = RoomProxy(activation['room'])
            os.chdir(room.shell.cwd)
            os.environ.update(getattr(room.shell, 'env', {}))
            for name in getattr(room.shell, 'env_file_keys', ()):
                os.environ.pop(name, None)
            bind_room(room)
            context = activation['resource_context']
            grants = tuple(SimpleNamespace(**grant) for grant in context.get('grants', ()))
            context = SimpleNamespace(**{**context, 'grants': grants})
            for module in self.modules:
                factory = getattr(module, 'create_adapter', None)
                if callable(factory):
                    try:
                        inspect.signature(factory).bind(self.modules)
                    except TypeError:
                        adapter = factory()
                    else:
                        adapter = factory(self.modules)
                    break
            if adapter is None:
                raise RuntimeError('This process has no load')
            adapter.initialize(context, room=room)
            _session = self
            threading.Thread(target=self.read, daemon=True, name='capability-pipe-reader').start()
            self.write({'event': 'ready', 'pid': self.pid})
            while True:
                request = self.requests.get()
                if request is None or request.get('operation') == 'shutdown':
                    break
                token = _step.set(request)
                try:
                    if request.get('operation') == 'ping':
                        if int(request.get('pid', self.pid)) != self.pid:
                            self.write({'event': 'error', 'error': 'This is not this capability pid'})
                            continue
                        reply = {'event': 'pong', 'pid': self.pid, 'seq': request.get('seq'), 'channel': request.get('channel', '')}
                    else:
                        handler = adapter.handle_async if getattr(adapter, 'is_async', False) else adapter.handle
                        result = handler({key: value for key, value in request.items() if key != 'request_id'})
                        if inspect.isawaitable(result):
                            result = asyncio.run(result)
                        reply = {'event': 'result', 'result': result}
                    reply['thread'] = request.get('thread', str(self.pid))
                    self.write(reply)
                except Exception as error:
                    self.write({'event': 'error', 'error_type': type(error).__name__, 'error': str(error), 'thread': request.get('thread', str(self.pid))})
                finally:
                    _step.reset(token)
        except Exception as error:
            self.write({'event': 'error', 'error_type': type(error).__name__, 'error': str(error)})
        finally:
            if adapter is not None:
                adapter.shutdown()
            bind_room(None)
            _session = None


def denial_in_output(exit_code, stderr, signatures):
    return bool(kernel_call('compute.denial_in_output', {'exit_code': exit_code, 'stderr': stderr, 'signatures': list(signatures)}))
