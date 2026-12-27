"""Generate native migration fixtures from the unchanged Python reference.

This is migration tooling, never a Rust kernel runtime dependency. Review
fixture diffs when intentionally changing the reference behavior.
"""

from __future__ import annotations

import json
import math
import random
import struct
import sys
import tempfile
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def write(path: Path, body: object) -> None:
    path.write_text(
        json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def main() -> None:
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument('--reference-root', type=Path, required=True,
                           help='Explicit checkout/archive of reference commit b6263ff6')
    arguments.add_argument('--check', action='store_true', help='Compare without rewriting committed fixtures')
    options = arguments.parse_args()
    reference = options.reference_root.resolve()
    if reference == ROOT or not (reference / 'kernel/resource/compile.py').is_file():
        arguments.error('reference-root must be a separate Python reference checkout')
    sys.path.insert(0, str(reference))
    from kernel.calculate.measure import count_tokens
    from kernel.resource.compile import entity_key
    from kernel.resource.memory.backends import LocalStore
    global write
    if options.check:
        def write(path: Path, body: object) -> None:
            actual = json.loads(path.read_text(encoding='utf-8'))
            if actual != body:
                raise SystemExit(f'Reference fixture differs: {path}')
    random_source = random.Random(31337)
    floating_cases = []
    while len(floating_cases) < 16:
        number = struct.unpack(">d", random_source.getrandbits(64).to_bytes(8, "big"))[0]
        if math.isfinite(number):
            floating_cases.append(number)
    identities = [
        {"scope": "chat"},
        {"scope": "中文😀", "nested": {"z": False, "a": [None, 1.0]}},
        *({"id": value} for value in [
            0, 1, -1, 2**53, 0.0, -0.0, 1.0, 1e-7, 1e-6, 1e-5,
            1e-4, 1e15, 1e16, 1e20, 1.23e-5, 1.2345678901234567,
            0.30000000000000004, 1.7976931348623157e308, 5e-324,
        ]),
        *({"id": value} for value in floating_cases),
    ]
    keys = []
    for identity in identities:
        for pid in (None, 41):
            body = {"kind": "memory", "identity": identity}
            if pid is not None:
                body["pid"] = pid
            keys.append({
                "kind": "memory", "identity": identity, "pid": pid,
                "canonical": json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
                "hash": entity_key("memory", identity, pid=pid),
            })
    tokens = [
        {"model": model, "content": content, "tokens": count_tokens(model, content)}
        for model in ("model", "")
        for content in ("", "a", "abcd", "abcde", "中文😀abcdef", "e\u0301", "👨‍👩‍👧‍👦", "https://site/image.PNG?query=1", "data:image/png;base64,AA", {"url": "image"}, {"url": ""}, None, {"url": 0}, {"url": None}, {"url": False}, {"url": []}, {"url": {}}, {"url": True}, {"url": 1})
    ]
    write(ROOT / "kernel/process/tests/python_contract_fixture.json", {
        "reference_commit": "b6263ff6", "entity_keys": keys, "tokens": tokens,
    })

    actions = [
        {"operation": "append", "kind": "user", "content": "你好😀\nfirst", "row_state": "asked"},
        {"operation": "append", "kind": "model", "content": "answer", "row_state": "answered"},
        {"operation": "append", "kind": "tool", "content": '{"file":"x"}', "row_state": "resulted"},
        {"operation": "append", "kind": "other", "content": "delegated", "row_state": ""},
        {"operation": "system", "name": "role", "text": "rules", "place": None, "replace": False, "until": ""},
        {"operation": "system", "name": "policy", "text": "policy", "place": 1, "replace": False, "until": "2999-01-01T00:00:00+00:00"},
        {"operation": "system", "name": "role", "text": "updated rules", "place": None, "replace": False, "until": ""},
    ]
    when = "2026-01-01T00:00:00.123456+00:00"
    with tempfile.TemporaryDirectory(prefix="linope-python-fixture-") as folder:
        store = LocalStore(Path(folder))
        for action in actions:
            arguments = {key: value for key, value in action.items() if key != "operation"}
            if action["operation"] == "append":
                store.append("shared", scope="chat", when=when, **arguments)
            else:
                store.write_system("shared", scope="chat", when=when, **arguments)
        files = {
            name: (Path(folder) / "shared" / name).read_text(encoding="utf-8")
            for name in ("rows.jsonl", "state.json")
        }
    write(ROOT / "kernel/scheduler/tests/python_memory_fixture.json", {
        "reference_commit": "b6263ff6", "resource_id": "shared", "scope": "chat",
        "when": when, "actions": actions, "files": files,
    })
    print('Python reference fixtures match' if options.check else 'Python reference fixtures written')


if __name__ == "__main__":
    main()
