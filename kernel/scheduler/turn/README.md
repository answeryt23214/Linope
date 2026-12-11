> Current migration: no frontend or capability transport is attached. External-capability commands report CapabilityNotConnected. Resource/memory/scheduler mechanisms remain. See [migration notes](../../../docs/capability-typescript-migration.md).

# turn

English | [中文](README.cn.md)

`book.rs` reexports the single `model_core::book::Book`. Leaders and sibling threads are tasks in ready/using/waiting queues. A free core takes the head; a completed waiter returns to the tail.

`Drive::admit` explicitly registers a deferred turn. An active leader's next sentence gets a distinct `pid.tN` task. `step` collects the completion mailbox, lands the result/error on that task, assigns free cores and emits `model.slot` changes. Worker notices preserve pid, turn_id and request_id.

Inference is not preempted or retried. Book wait interfaces remain available; Drive does not automatically call them. Ordinary commands retain synchronous capability exchanges and direct model calls. External conversation capabilities choose prompts and tools.

See [queue/task tests](tests/test_book.rs) and [two-core Drive tests](tests/test_native_drive.rs).
