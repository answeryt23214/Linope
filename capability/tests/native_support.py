"""Integration-test client for the real Rust kernel, not a Python kernel shim."""
from __future__ import annotations
import json
import os
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from connection.transport.kernel_session import kernel_command

PROJECT = Path(__file__).resolve().parents[2]

class NativeKernel:
    def __init__(self, cwd: Path, environment: dict | None = None):
        self.process = subprocess.Popen(
            [*kernel_command(), 'server'], cwd=cwd,
            env={**os.environ, 'PYTHONPATH': str(PROJECT), 'LINOPE_ROOT': str(PROJECT),
                 'LINOPE_PYTHON': sys.executable, 'PYTHONIOENCODING': 'utf-8',
                 **(environment or {})},
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None,
            text=True, encoding='utf-8',
        )
        self.events = []
        self.number = 0
        assert self.read()['kind'] == 'session.started'

    def read(self):
        raw = self.process.stdout.readline()
        if not raw:
            raise RuntimeError(f'Native kernel exited: {self.process.poll()}')
        event = json.loads(raw)
        assert event['version'] == 1
        if self.events:
            assert event['seq'] > self.events[-1]['seq']
        self.events.append(event)
        return event

    def request(self, line):
        self.number += 1
        ident = f'test-{self.number}'
        self.process.stdin.write(json.dumps({'command': line, 'id': ident}, ensure_ascii=False) + '\n')
        self.process.stdin.flush()
        while True:
            event = self.read()
            if event.get('request_id') == ident and event['kind'] in {'command.completed', 'command.failed'}:
                return event

    def call(self, line):
        event = self.request(line)
        assert event['kind'] == 'command.completed', event
        return event['data'].get('value')

    def close(self):
        if self.process.poll() is None:
            self.process.stdin.write('{"command":"exit"}\n')
            self.process.stdin.flush()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.process.stdin.close()
        self.process.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

@contextmanager
def native_tool(plugin: Path, cwd: Path, mode='workspace-write'):
    with tempfile.TemporaryDirectory(prefix='linope-capability-test-') as directory:
        root = Path(directory)
        (root / 'capability').mkdir()
        table = {'test.tool': {
            'argv': [sys.executable, '-m', 'capability.program', str(plugin.resolve())],
            'resources': [{'kind': 'tool', 'identity': {'id': 'test.tool'}},
                          {'kind': 'sandbox', 'identity': {'root': 'workspace'},
                           'call_params': {'mode': mode, 'scope': 'host'}}],
            'settings': {}, 'changes': [],
        }}
        (root / 'capability/programs.json').write_text(json.dumps(table), encoding='utf-8')
        with NativeKernel(cwd, {'LINOPE_ROOT': str(root)}) as kernel:
            pid = kernel.call('process start test.tool')['processes'][0]['pid']
            def load(arguments):
                result = kernel.call(f'load tool {pid} -- {json.dumps(arguments, ensure_ascii=False)}')
                return json.loads(result) if isinstance(result, str) else result
            yield load
