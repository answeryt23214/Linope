"""Memory data stays in the store. Admission stays in the scheduler."""

from pathlib import Path

import pytest

from kernel.resource.lease import ResourceLeaseManager
from kernel.resource.memory.footprint import footprint
from kernel.resource.memory.runtime import MemoryRuntime
from kernel.resource.memory.state import open_state
from kernel.scheduler.access import remember


def test_an_expired_section_drops_on_read_and_survives_reopen(tmp_path: Path, monkeypatch) -> None:
    from datetime import datetime, timezone

    from kernel.resource.memory import backends
    from kernel.resource.memory.backends import LocalStore

    monkeypatch.setattr(
        backends,
        "_utc_now",
        lambda: datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    store = LocalStore(tmp_path)
    store.write_system(
        "mem",
        scope="chat",
        name="stay.md",
        text="stay",
        place=None,
        replace=False,
        when="2026-01-01T00:00:00+00:00",
        until="",
    )
    store.write_system(
        "mem",
        scope="chat",
        name="gone.md",
        text="gone",
        place=None,
        replace=False,
        when="2026-01-01T00:00:00+00:00",
        until="2026-01-02T00:00:00+00:00",
    )
    reopened = LocalStore(tmp_path)
    assert reopened.system_text("mem") == "stay\n\ngone"
    monkeypatch.setattr(
        backends,
        "_utc_now",
        lambda: datetime(2026, 1, 3, tzinfo=timezone.utc),
    )
    assert reopened.system_text("mem") == "stay"
    assert reopened.take_expired("mem") == [
        {"name": "gone.md", "until": "2026-01-02T00:00:00+00:00"}
    ]
    assert reopened.take_expired("mem") == []
    third = LocalStore(tmp_path)
    assert third.system_text("mem") == "stay"


def test_a_new_memory_is_a_scope_handle() -> None:
    assert open_state({"scope": "chat"}) == {"scope": "chat", "backend": ""}


def test_a_row_keeps_the_original_text() -> None:
    runtime = MemoryRuntime()
    address = runtime.append(
        resource_id="mem",
        scope="chat",
        holders=[("7", ("message",))],
        writer_pid="7",
        kind="user",
        content="hello",
        row_state="asked",
    )
    assert address == "chat/message/0"
    row = runtime.store.row("mem", "message/0")
    assert row is not None
    assert row.content == "hello"
    assert row.tokens > 0


def test_prompt_budget_raises_when_the_page_exceeds_the_limit() -> None:
    from kernel.resource.memory.footprint import ContextCapacity
    from kernel.scheduler.access import prompt_budget

    page = {"rows": [{"content": "x" * 2000}]}
    with pytest.raises(ContextCapacity, match="context_capacity"):
        prompt_budget(None, (), page, context_limit=100)


def test_the_prompt_budget_uses_the_model_limit() -> None:
    small = footprint(context_limit=100, system="x" * 40, message="y" * 40)
    assert small.available < 100
    assert small.output_reserve == 12
    assert small.safety_margin == 2
    empty = footprint(context_limit=0, system="hello")
    assert empty.available == -empty.used


def test_a_named_lookup_is_not_an_access_right() -> None:
    with pytest.raises(PermissionError, match="address space"):
        ResourceLeaseManager().memory_named("chat")


def test_the_public_address_entry_is_the_scheduler() -> None:
    from kernel.communication import address

    assert address.remember is remember
