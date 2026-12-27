> Current migration: no frontend or capability transport is attached. External-capability commands report CapabilityNotConnected. Resource/memory/scheduler mechanisms remain. See [migration notes](../../../docs/capability-typescript-migration.md).

# process_manager

English | [中文](README.cn.md)

`CapabilityProcess` owns a real child, activation, stdin and lifecycle. One stdout reader frames JSONL; stderr is diagnostic. `open_program` waits for ready, `begin_exchange`/`end_exchange` enforce admission, `next_for` buffers results for other threads, and `stop` shuts down/reaps the child and removes its secret copy.

`client.rs` supplies correlated `Receipt` completion/waits. `handle.rs` exposes only a pid. `liveness.rs` checks Windows creation time, Linux proc start time or macOS ps start time to detect PID reuse. `reaper.rs` and `monitor.rs` expose cleanup interfaces.

The [command runtime](../../command/runtime.rs) handles reverse commands outside the process lock and coordinates resource, ledger and task cleanup. No parent-child stop tree is introduced.
