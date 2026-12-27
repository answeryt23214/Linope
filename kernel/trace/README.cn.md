> Current migration: no frontend or capability transport is attached. External-capability commands report CapabilityNotConnected. Resource/memory/scheduler mechanisms remain. See [migration notes](../../docs/capability-typescript-migration.md).

# trace

[English](README.md) | 中文

两份只追加的文件。调度器和模型页都不读它们。

## 契约

| 文件 | 它存什么 | 命令 |
|---|---|---|
| `.linope/activity.jsonl` | 进程是 `sleeping`、`self`、`with` 还是 `closed`，按发生顺序。`with` 可以点名对方和方式，例如 `task`。 | `trace <pid>` 打印该进程 |
| `.linope/log/session.jsonl` | 回合日志：人键入的每一行，以及模型每次写完时的原文和判定。人键入的行没有 pid。 | `log` 按时间顺序打印每一行。`log <pid>` 只打印 `pid` 相符的行。 |

`activity.rs` 是 `ActivityLog`。`journal.rs` 是 `Journal`。`journal_path` 是工作目录下的 `.linope/log/session.jsonl`。`journal_beside` 是账本文件旁边的日志。

`kernel/command/log.rs` 返回结构化日志。文件缺失时报 `No turn log yet`；pid 无匹配行或格式错误也返回结构化错误。单次命令错误退出码为 2，显示由宿主处理。

没有活窗口时，`trace` 读取已保存的活动文件。命令入口在 [`kernel/command/process`](../command/process/README.cn.md)。

## 已知限制与暂缓事项

- **没有跨度树** — 诊断记录是可选的，持有 `trace_id`、错误文本和错误所在处。它不是第二套完成状态，也不持久化任务状态。

## 运行日志

`log runtime` 和桌面「设置 → 运行日志」共用 `context.search` 的诊断视图。查询按请求合并计时、调用关系和诊断事件，不把结果写回业务归档。诊断分卷位于 `.linope/file_system/diagnostics/<kernel_epoch>/`，只轮转、不自动删除。旧的 `log`、`log <pid>` 和 `trace <pid>` 保持原语义。

