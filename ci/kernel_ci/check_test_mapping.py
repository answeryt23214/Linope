"""Validate the complete reference-test inventory and its native suite links.

The map is traceability at behavior-group level; it is not measured coverage.
"""
from __future__ import annotations
import ast
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

def main() -> int:
    mapping = json.loads((ROOT / 'docs/kernel-python-test-map.json').read_text(encoding='utf-8'))
    baseline = mapping['reference_commit']
    files = subprocess.check_output(['git', 'ls-tree', '-r', '--name-only', baseline, 'kernel'], cwd=ROOT, text=True).splitlines()
    expected = {}
    for name in files:
        if not name.endswith('.py') or '/tests/' not in name:
            continue
        source = subprocess.check_output(['git', 'show', f'{baseline}:{name}'], cwd=ROOT, encoding='utf-8')
        cases = {node.name for node in ast.walk(ast.parse(source))
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith('test_')}
        if cases:
            expected[name] = cases
    actual = {}
    for group in mapping['groups']:
        name = group['python_file']
        assert name not in actual, f'duplicate group: {name}'
        actual[name] = set(group['python_tests'])
        assert group['rust'], f'no native test mapping: {name}'
        for target in group['rust']:
            source = (ROOT / target['file']).read_text(encoding='utf-8')
            tests = set(re.findall(r'#\[test\]\s*(?:#\[[^\n]*\]\s*)*fn\s+(\w+)', source))
            assert target['tests'] and set(target['tests']) <= tests, f'bad native test link: {target}'
    assert actual == expected, 'reference test inventory differs from behavior map'
    print(f'Behavior map verified: {len(actual)} reference files / {sum(map(len, actual.values()))} functions; native targets exist')
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
