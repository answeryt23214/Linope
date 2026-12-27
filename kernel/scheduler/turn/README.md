# turn

English | [中文](README.cn.md)

`book.rs` reexports the single `model_core::book::Book`. Leaders and sibling threads are tasks in ready/using/waiting queues. A free core takes the head; a completed waiter returns to the tail.

`Drive::admit` explicitly registers a deferred turn. An active leader's next sentence gets a distinct `pid.tN` task. `step` collects the completion mailbox, lands the result/error on that task, assigns free cores and emits `model.slot` changes. Worker notices preserve pid, turn_id and request_id.

Inference is not preempted or retried. Book wait interfaces remain available; Drive does not automatically call them. `model run` submits one inference. For `load tool … with model`, the runtime collects results by `tool_call_id` and enqueues at most one follow-up per batch. The kernel sets no overall time limit. Drive schedules inference only.

See [queue/task tests](tests/test_book.rs) and [two-core Drive tests](tests/test_native_drive.rs).
