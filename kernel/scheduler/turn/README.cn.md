> Current migration: no frontend or capability transport is attached. External-capability commands report CapabilityNotConnected. Resource/memory/scheduler mechanisms remain. See [migration notes](../../../docs/capability-typescript-migration.md).

# turn

[English](README.md) | 中文

`book.rs` 重新导出 `model_core::book::Book`，始终只有一份调度记录。进程组长和同组线程统一为 task，以任务 id 排入 ready/using/waiting；空闲核领取队头，等待结束的任务回到队尾。一条任务同时只属于一条队列。

`drive.rs` 的 `Drive::admit` 显式登记延迟回合。首轮使用组长，组长仍在执行时，新句子使用 `pid.tN`，保持独立 PC/寄存器。`step` 先处理完成邮箱，将结果或错误落到对应 task，再为 ready 队头分配空闲核。后台线程只执行已分配的模型调用，模型通知携带 pid、turn_id、request_id；核占用变化发出 `model.slot`。

调用不抢占，失败不重试。Book 的 `begin_wait`/`finish_wait` 保留，但 Drive 不自动调用它们。普通命令仍保持同步能力交换和直接 `model run`；没有把延迟队列自动加入所有命令。外部对话能力决定模型正文和后续工具调用，调度器不解释回复。

测试见 [`tests/test_book.rs`](tests/test_book.rs) 和 [`tests/test_native_drive.rs`](tests/test_native_drive.rs)，覆盖队尾返回、独立 task、两核同时执行及先空闲核领取下一句。
