# turn

[English](README.md) | 中文

`book.rs` 重新导出 `model_core::book::Book`，始终只有一份调度记录。进程组长和同组线程统一为 task，以任务 id 排入 ready/using/waiting；空闲核领取队头，等待结束的任务回到队尾。一条任务同时只属于一条队列。

`drive.rs` 的 `Drive::admit` 显式登记延迟回合。首轮使用组长，组长仍在执行时，新句子使用 `pid.tN`，保持独立 PC/寄存器。`step` 先处理完成邮箱，将结果或错误落到对应 task，再为 ready 队头分配空闲核。后台线程只执行已分配的模型调用，模型通知携带 pid、turn_id、request_id；核占用变化发出 `model.slot`。

调用不抢占，失败不重试。Book 的 `begin_wait`/`finish_wait` 保留，但 Drive 不自动调用它们。`model run` 只提交一次推理。`load tool … with model` 由内核收齐本轮工具结果，按 `tool_call_id` 配对后按需再次入队。整次作答没有内核时限。Drive 只调度推理。

测试见 [`tests/test_book.rs`](tests/test_book.rs) 和 [`tests/test_native_drive.rs`](tests/test_native_drive.rs)，覆盖队尾返回、独立 task、两核同时执行及先空闲核领取下一句。
