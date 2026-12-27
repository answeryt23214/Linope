> Current migration: no frontend or capability transport is attached. External-capability commands report CapabilityNotConnected. Resource/memory/scheduler mechanisms remain. See [migration notes](../../docs/capability-typescript-migration.md).

# trace

English | [中文](README.cn.md)

Two append-only files. The scheduler and the model page do not read either of them.

## Contract

| File | What it stores | Command |
|---|---|---|
| `.linope/activity.jsonl` | Whether a process is `sleeping`, `self`, `with`, or `closed`, in the order it happened. `with` may name a counterpart and a way such as `task`. | `trace <pid>` prints that process |
| `.linope/log/session.jsonl` | The turn journal: each line a person typed, and the original text and verdict each time the model finishes a write. A typed line has no pid. | `log` prints every line in time order. `log <pid>` prints only rows whose `pid` matches. |

`activity.rs` is `ActivityLog`. `journal.rs` is `Journal`. `journal_path` is `.linope/log/session.jsonl` under the working directory. `journal_beside` is the journal next to a ledger file.

`kernel/command/log.rs` returns structured journal rows. A missing file reports `No turn log yet`; an unmatched or invalid pid also returns a structured error. One-shot failures exit 2; the host renders presentation.

`trace` with no living window reads the saved activity file. The command entry is [`kernel/command/process`](../command/process/README.md).

## Known Limitations and Deferred Work

- **No span tree** — a diagnostic record is optional and holds `trace_id`, the error text, and where the error is. It is not a second completion status and it does not persist task state.

## 运行日志

`log runtime` 和桌面「设置 → 运行日志」共用 `context.search` 的诊断视图。查询按请求合并计时、调用关系和诊断事件，不把结果写回业务归档。诊断分卷位于 `.linope/file_system/diagnostics/<kernel_epoch>/`，只轮转、不自动删除。旧的 `log`、`log <pid>` 和 `trace <pid>` 保持原语义。

