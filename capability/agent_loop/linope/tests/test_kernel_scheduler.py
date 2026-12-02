"""The outer scheduler only shortens a selector and forwards a short show."""

import pytest

from capability.agent_loop.linope.kernel_scheduler import clamp_selector, show_command


def test_a_short_named_span_is_unchanged() -> None:
    selector, notice = clamp_selector("chat/message/8", "message/0-1", 7)
    assert selector == "message/0-1"
    assert notice == ""


def test_a_question_inside_six_rows_has_no_notice() -> None:
    selector, notice = clamp_selector("chat/message/2", "", 7)
    assert selector == "chat/message/0-2"
    assert notice == ""


def test_rows_past_six_are_named_in_the_notice() -> None:
    selector, notice = clamp_selector("chat/message/8", "", 7)
    assert selector == "chat/message/3-8"
    assert "The current context is outside the scheduler's range." in notice
    assert "chat/message/3-8" in notice
    assert "chat/message/0-2" in notice


def test_a_named_span_past_six_rows_is_shortened() -> None:
    selector, notice = clamp_selector("chat/message/20", "message/0-20", 7)
    assert selector == "chat/message/15-20"
    assert "chat/message/15-20" in notice
    assert "message/0-14" in notice


def test_a_wide_show_does_not_call_dispatch(monkeypatch) -> None:
    called: list[object] = []

    def dispatch_main(*args: object, **kwargs: object) -> None:
        called.append((args, kwargs))

    monkeypatch.setattr("kernel.command.dispatch.main", dispatch_main)
    notice = show_command(7, "message/0-6", runtime=object())
    assert called == []
    assert "The current context is outside the scheduler's range." in notice


def test_a_short_show_uses_the_existing_command(monkeypatch) -> None:
    called: list[tuple[object, object]] = []

    def dispatch_main(*args: object, **kwargs: object) -> None:
        called.append((args, kwargs))

    monkeypatch.setattr("kernel.command.dispatch.main", dispatch_main)
    runtime = object()
    line = show_command(7, "message/0-5", runtime=runtime)
    assert line == "show 7 message/0-5"
    assert called == [(
        (["show", "7", "message/0-5"],),
        {"runtime": runtime, "request": {"line": "show 7 message/0-5"}},
    )]


def test_a_bad_address_still_raises() -> None:
    with pytest.raises(ValueError, match="Bad address"):
        clamp_selector("message/nope", "", 7)


def test_a_short_show_without_a_runtime_is_only_the_line(monkeypatch) -> None:
    called: list[object] = []
    monkeypatch.setattr(
        "kernel.command.dispatch.main",
        lambda *args, **kwargs: called.append((args, kwargs)),
    )
    assert show_command(7, "message/3-5") == "show 7 message/3-5"
    assert called == []
