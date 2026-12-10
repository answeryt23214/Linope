"""Check the native kernel and external capability boundary, excluding artifacts."""
from __future__ import annotations
import ast
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKIP = {'target', '__pycache__', 'node_modules', '.venv', '.git'}
RULES = (
    ('pyo3', 'embedded Python kernel'),
    ('spec_from_file_location', 'kernel loads a plugin'),
    ('package.json', 'kernel parses a package manifest'),
    ('linope.command', 'kernel interprets package commands'),
    ('import capability', 'kernel imports capability implementation'),
    ('from capability', 'kernel imports capability implementation'),
    ('\x1b[', 'kernel renders terminal ANSI'),
)

def sources(root: Path):
    for folder, children, files in os.walk(root):
        children[:] = [name for name in children if name not in SKIP]
        for name in files:
            yield Path(folder) / name

def failures() -> list[str]:
    errors = []
    for path in sources(ROOT / 'kernel'):
        relative = path.relative_to(ROOT).as_posix()
        if path.suffix in {'.py', '.pyc', '.pyo'}:
            errors.append(f'{relative}: Python source/cache remains in native kernel')
        if path.suffix != '.rs' or 'tests' in path.parts or path.name == 'test_support.rs':
            continue
        for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
            for needle, reason in RULES:
                if needle in line:
                    errors.append(f'{relative}:{number}: {reason}')
    for directory in ('capability', 'connection', 'bindings', 'tui'):
        for path in sources(ROOT / directory):
            if path.suffix != '.py':
                continue
            text = path.read_text(encoding='utf-8-sig')
            for node in ast.walk(ast.parse(text, filename=str(path))):
                imports = ([node.module or ''] if isinstance(node, ast.ImportFrom)
                           else [alias.name for alias in node.names] if isinstance(node, ast.Import) else [])
                if any(name == 'kernel' or name.startswith('kernel.') for name in imports):
                    errors.append(f'{path.relative_to(ROOT)}:{node.lineno}: imports removed Python kernel')
            if '"-m", "kernel.' in text or "'-m', 'kernel." in text:
                errors.append(f'{path.relative_to(ROOT)}: launches removed Python kernel')
    return errors

def main() -> int:
    errors = failures()
    print('\n'.join(errors) if errors else 'Native kernel boundary passed: no Python kernel, plugin imports or UI rendering')
    return bool(errors)

if __name__ == '__main__':
    raise SystemExit(main())
