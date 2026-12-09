# -*- coding: utf-8 -*-
"""plugin-unit sample: DeepSeek search request and result shape."""

from __future__ import annotations

import importlib.util
import json
import os
import unittest
from pathlib import Path
from unittest import mock


def _load():
    path = Path(__file__).resolve().parents[1] / "deepseek_plugin.py"
    spec = importlib.util.spec_from_file_location("deepseek_plugin_leaf", path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DeepSeekPluginTest(unittest.TestCase):
    def setUp(self) -> None:
        self.plugin = _load()
        self.plugin._secret = lambda name: os.environ.get(name) or None

    def test_missing_key_fails_the_call(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            out = json.loads(self.plugin.load("tool", {"query": "DeepSeek V4"}))
        self.assertFalse(out["success"])
        self.assertEqual(out["error"], "missing DEEPSEEK_API_KEY")

    def test_empty_query_fails_the_call(self) -> None:
        out = json.loads(self.plugin.load("tool", {"query": "  "}))
        self.assertFalse(out["success"])
        self.assertEqual(out["error"], "query must be a non-empty string")

    def test_query_over_128_characters_is_not_sent(self) -> None:
        def fail_post(url, body, headers):
            raise AssertionError("query over the limit must not be sent")

        self.plugin._post = fail_post
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test"}):
            out = json.loads(self.plugin.load("tool", {"query": "字" * 129}))
        self.assertEqual(out, {"success": False, "error": "query must be at most 128 characters"})

    def test_request_and_results(self) -> None:
        seen = {}

        def fake_post(url, body, headers):
            seen.update(url=url, body=body, headers=headers)
            payload = {
                "results": [
                    {
                        "title": "DeepSeek V4",
                        "url": "https://example.com/v4",
                        "summary": " Long summary ",
                        "snippet": "short",
                        "content": "full page",
                    },
                    {"title": "", "url": ""},
                    "not a result",
                    {"url": "https://example.com/notes", "snippet": "only snippet"},
                ],
            }
            return payload, b"", None

        self.plugin._post = fake_post
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test"}):
            out = json.loads(self.plugin.load("tool", {"query": " DeepSeek V4 ", "limit": 50}))
        self.assertEqual(seen["url"], "https://api.deepseek.com/v1/tools/search")
        self.assertEqual(seen["headers"]["Authorization"], "Bearer sk-test")
        self.assertEqual(seen["body"], {"query": "DeepSeek V4", "count": 10, "need_content": True})
        self.assertTrue(out["success"])
        self.assertEqual(
            out["data"]["web"],
            [
                {
                    "title": "DeepSeek V4",
                    "url": "https://example.com/v4",
                    "description": "Long summary",
                    "position": 1,
                },
                {
                    "title": "",
                    "url": "https://example.com/notes",
                    "description": "only snippet",
                    "position": 4,
                },
            ],
        )

    def test_http_error_is_returned_as_error(self) -> None:
        self.plugin._post = lambda url, body, headers: (None, b"", self.plugin._error("HTTP 401: Unauthorized"))
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "bad"}):
            out = json.loads(self.plugin.load("tool", {"query": "q"}))
        self.assertEqual(out, {"success": False, "error": "HTTP 401: Unauthorized"})

    def test_schema_matches_the_other_providers(self) -> None:
        (schema,) = self.plugin.tool_schemas()
        self.assertEqual(schema["name"], "deepseek")
        self.assertEqual(schema["parameters"]["required"], ["query"])


if __name__ == "__main__":
    unittest.main()
