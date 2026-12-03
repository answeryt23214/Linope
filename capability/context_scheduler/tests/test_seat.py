"""The conversation process executes one command line and shows the model the result."""

from __future__ import annotations

import json
import shlex

import pytest

from capability.context_scheduler import seat_plugin


def test_a_text_command_runs_and_its_result_returns_to_the_model(monkeypatch) -> None:
    calls = _install(monkeypatch, [_command_turn(), "找到了"], {"process start tools.glob": "pid=12 capability=tools.glob"})

    assert seat_plugin._ask("找 README") == "找到了"

    assert [line for line in calls if line.startswith("process start ")] == ["process start tools.glob"]
    assert sum(line.startswith("show ") for line in calls) == 1
    sent = _messages(calls, 1)
    assert {"role": "user", "content": seat_plugin._command_page("process start tools.glob", "pid=12 capability=tools.glob")} in sent
    assert "process start tools.read" not in json.dumps(sent, ensure_ascii=False)


def test_a_pointer_becomes_the_page_command(monkeypatch) -> None:
    pointer = '{"pointer":"load tool 12 -- ","body":{"pattern":"README*"}}'
    command = 'load tool 12 -- {"pattern": "README*"}'
    calls = _install(monkeypatch, [pointer, "找到了"], {command: "pid=12"})

    assert seat_plugin._ask("找 README") == "找到了"

    assert command in calls


def test_mixed_commands_are_rejected_and_not_run(monkeypatch) -> None:
    text = "先启动需要的工具。\nprocess start tools.glob\nprocess start tools.read"
    calls = _install(monkeypatch, [text, "好"], {})

    assert seat_plugin._ask("找 README") == "好"

    assert not any(line.startswith("process start ") for line in calls)
    sent = _messages(calls, 1)
    assert sent[-1] == {
        "role": "user",
        "content": seat_plugin._rejection(text),
    }
    assert "一次只能一条" in sent[-1]["content"]


def test_a_plain_answer_is_returned_unchanged(monkeypatch) -> None:
    calls = _install(monkeypatch, ["项目分析在这里"], {})

    assert seat_plugin._ask("请你详细分析桌面上的Linope项目") == "项目分析在这里"
    assert not any(line.startswith("process start ") for line in calls)


def test_a_failed_command_is_shown_to_the_model(monkeypatch) -> None:
    def fail(_line: str) -> str:
        raise RuntimeError("no such capability")

    calls = _install(monkeypatch, [_command_turn(), "改一条"], {}, command=fail)

    assert seat_plugin._ask("找 README") == "改一条"

    sent = _messages(calls, 1)
    assert "no such capability" in sent[-1]["content"]


def test_eight_command_rounds_stop(monkeypatch) -> None:
    _install(monkeypatch, [_command_turn()] * 8, {"process start tools.glob": "pid=12"})

    with pytest.raises(RuntimeError, match="command lines"):
        seat_plugin._ask("找 README")


def _command_turn() -> dict[str, object]:
    return {
        "type": "model_turn",
        "blocks": [
            {"type": "text", "text": "process start tools.glob"},
            {"type": "reasoning", "text": "process start tools.read"},
        ],
        "finish_reason": "stop",
    }


def _install(monkeypatch, replies: list[object], results: dict[str, str], command=None):
    calls: list[str] = []
    pending = list(replies)

    def run_line(line: str):
        calls.append(line)
        if line.startswith("show "):
            return {"memory": {"system": "rules", "items": []}}
        if line.startswith("model run -- "):
            if not pending:
                raise AssertionError("the model was asked again")
            return pending.pop(0)
        if command is not None:
            return command(line)
        if line not in results:
            raise AssertionError(line)
        return results[line]

    monkeypatch.setenv("LINOPE_PID", "7")
    monkeypatch.setattr(seat_plugin, "run_line", run_line)
    return calls


def _messages(calls: list[str], index: int) -> list[dict[str, str]]:
    runs = [line for line in calls if line.startswith("model run -- ")]
    payload = json.loads(shlex.split(runs[index], posix=True)[-1])
    return payload["messages"]
