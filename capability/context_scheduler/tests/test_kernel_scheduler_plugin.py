"""The scheduler tool returns a short selector and refuses other loads."""

import pytest

from capability.context_scheduler.kernel_scheduler_plugin import load


def test_a_long_address_returns_six_rows_and_a_notice() -> None:
    text = load(
        "tool",
        {"pid": 7, "question_address": "chat/message/8"},
    )
    assert "The current context is outside the scheduler's range." in text
    assert "chat/message/3-8" in text
    assert "chat/message/0-2" in text
    assert text.endswith("chat/message/3-8")


def test_another_kind_is_refused() -> None:
    with pytest.raises(ValueError, match="cannot load message"):
        load("message", {"pid": 7, "question_address": "chat/message/8"})
