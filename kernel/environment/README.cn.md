# environment

[English](README.md) | 中文

Rust 为每个能力进程显式持有 `KernelEnvironment`，由启动协调器传递；不修改内核自身的 cwd，也不以全局 Python room 保存内核状态。外部 Python 进程只收到序列化房间快照，并通过原有 `process_adapter.py` 的 RPC 代理请求内核操作。

| 文件 | 当前职责 |
|---|---|
| `room.rs`、`current.rs` | 建造/导出显式房间，包含 shell、policy、filesystem、identity、compute 和 lifecycle |
| `shell.rs` | pid、能力名、cwd、env 文件位置与准许读取的秘密名称 |
| `policy.rs`、`lifecycle.rs` | 启停期限、运行时间、工作集样本、内存及心跳比较；不充当虚拟页表或推理抢占器 |
| `filesystem.rs` | 将外部 sandbox policy 的 roots/scope 变成文件视图；优先执行更具体路径上的只读限制 |
| `mount.rs` | 路径正规化、已有符号链接解析、边界与敏感路径检查 |
| `file_io.rs` | 经过授权的 resolve/read/write，相对路径以房间工作目录为基准 |
| `identity.rs` | 按声明筛选秘密、延迟读取、命名副本和子进程环境净化 |
| `compute.rs` | 验证工作目录、生成命令许可、启动外部程序并收集输出与超时 |
| `sandbox_vocab.rs`、`confine.rs` | 调用外部 `capability.sandbox.gate` 协议；包装命令并解释拒绝/运行器不可用结果 |
| `host_adapter.rs` | Linux 尽力设置宿主地址空间限制；Windows Job 仍由宿主监督器负责，不伪装成记忆页 |
| `session_mode.rs` | 会话模式记录的 JSONL 读写 |

模式名称属于现有协议；策略与平台沙盒仍在 [capability/sandbox](../../capability/sandbox/README.cn.md)。没有可用隔离器时，受限命令拒绝执行。`danger-full-access` 保留直接命令行为。文件秘密访问与外部命令均由实际连接的 pid 授权，正文自报身份无效。

Windows 已执行实际验证；Linux/macOS 仍需在对应平台验证沙盒和宿主机制。完整结果见 [迁移验收](../../docs/kernel-rust-migration.cn.md)。
