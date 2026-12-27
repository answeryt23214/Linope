# 当前验证状态

内核已提供每个工作区一个本地 IPC 服务，并在 Windows 测试中核对了句柄、别名、共享、撤销和凭证失效。桌面与 TUI 可以连接这个服务。Linux/macOS 的套接字代码尚未在对应系统上运行。完整的能力进程上线仍以 `scripts/check-connection.mjs` 的结果为准，不把平台沙箱的 full/partial 标签当作内部资源隔离已经完成。

Windows 本机已验证 ACL、restricted-token 的只读拒绝/工作区写入/越界拒绝，以及 PTY 收发、超时、取消和退出清理。模型、搜索、MCP 和 Docker 使用本地替身验证；没有调用付费模型 API，没有宣称真实外部服务已验证。

Linux/macOS 原生执行尚未验证。Linux 保留 bwrap/Landlock runner 选择，macOS 保留 Seatbelt 方案；无法使用限制后端时明确失败。Windows 仍为 partial enforcement：不限制读取/网络，Everyone ACE 和 NTFS 硬链接边界仍存在。

终端 desktop/preview 可选后端、旧独立 V4A patch 后端等原不可用功能仍明确不可用。现有 Pi 会话业务库保留；旧内核管道入口已移除。

查看 [实施说明](docs/capability-typescript-migration.md) 和 [源文件去向](docs/capability-ts-migration-map.json)。
