# -*- coding: utf-8 -*-
"""plugin-unit sample: load the run_code leaf by file."""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


def _load():
    path = Path(__file__).resolve().parents[1] / "run_code_plugin.py"
    spec = importlib.util.spec_from_file_location("run_code_plugin_leaf", path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RunCodePluginTest(unittest.TestCase):
    def setUp(self) -> None:
        self.run_code = _load()

    def test_leaf_identity_and_tool_contract(self) -> None:
        self.assertEqual(self.run_code.PLUGIN_NAME, "run_code")
        schemas = self.run_code.tool_schemas()
        self.assertEqual(schemas[0]["name"], "run_code")
        self.assertEqual(schemas[0]["parameters"]["required"], ["code", "description"])

    def test_returns_print_and_value(self) -> None:
        payload = json.loads(
            self.run_code.dispatch(
                "run_code",
                {
                    "code": "print('seen')\nreturn {'n': 1 + 1}",
                    "description": "Add one and one",
                },
            )
        )
        self.assertTrue(payload["success"], payload)
        self.assertEqual(payload["logs"], ["seen"])
        self.assertEqual(payload["result"], {"n": 2})

    def test_calls_read_tool(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "notes.txt").write_text("alpha\n", encoding="utf-8")
            payload = json.loads(
                self.run_code.dispatch(
                    "run_code",
                    {
                        "code": "return tools.read({'file_path': 'notes.txt'})['content']",
                        "description": "Read notes through tools",
                    },
                    workspace=directory,
                )
            )
        self.assertTrue(payload["success"], payload)
        self.assertIn("alpha", payload["result"])

    def test_write_follows_the_bound_room(self) -> None:
        from capability.tests.native_support import native_tool
        plugin = Path(__file__).resolve().parents[1] / 'run_code_plugin.py'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            body = {'code': "return tools.write({'file_path': 'made.txt', 'content': 'hello'})", 'description': 'Write a file'}
            with native_tool(plugin, root, 'read-only') as load:
                denied = load(body)
            self.assertTrue(denied['success'], denied)
            self.assertFalse(denied['result']['success'])
            self.assertFalse((root / 'made.txt').exists())
            with native_tool(plugin, root, 'workspace-write') as load:
                allowed = load(body)
            self.assertTrue(allowed['success'], allowed)
            self.assertEqual((root / 'made.txt').read_text(encoding='utf-8'), 'hello')

    def test_rejects_calling_itself(self) -> None:
        payload = json.loads(
            self.run_code.dispatch(
                "run_code",
                {
                    "code": "return tools.run_code({'code': 'return 1', 'description': 'again'})",
                    "description": "Recurse into run_code",
                },
            )
        )
        self.assertFalse(payload["success"])
        self.assertIn("cannot call itself", payload["error"])


if __name__ == "__main__":
    unittest.main()
