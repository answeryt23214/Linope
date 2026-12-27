> Current migration: no frontend or capability transport is attached. External-capability commands report CapabilityNotConnected. Resource/memory/scheduler mechanisms remain. See [migration notes](../../../docs/capability-typescript-migration.md).

# process_manager

[English](README.md) | 中文

`CapabilityProcess` 拥有真实子进程、activation、输入管道及状态。一个 stdout 读取线程负责 JSONL 组帧，另一线程把 stderr 转为诊断。请求等待只消费已分派的帧，不重复读取管道；分段 JSON、notice、反向 command、迟到 pong 和最终结果分别处理。

| 文件 | 职责 |
|---|---|
| `capability_process.rs` | spawn/open_program、begin/end_exchange、next/next_for、stop；非 threads 能力拒绝重入，带 thread 的结果可缓冲分流 |
| `client.rs` | `Receipt` 的 ready/complete/限时 wait，与账本分离 |
| `handle.rs` | 只有 pid 的对外 `ProcessHandle` |
| `lifecycle.rs` | created/starting/running/stopping/stopped/failed 状态 |
| `liveness.rs` | Windows 创建时间、Linux proc 启动时间、macOS ps 启动时间与存活检查，检测 PID 复用 |
| `reaper.rs`、`monitor.rs` | 死进程的清理回调与窄接口导出 |

[命令运行时](../../command/runtime.rs) 负责交换期间执行反向命令；执行时不持有整个能力调用的资源锁。内核停止路径统一回收进程、租约、记录、task 和秘密副本。没有增加父子联动停止。
