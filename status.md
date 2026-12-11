# 当前验证状态

当前交付是相互断开的 Rust 内核、TUI/桌面和独立 Node.js 24 能力包，尚未恢复端到端代理服务。

Windows 本机已验证 ACL、restricted-token 的只读拒绝/工作区写入/越界拒绝，以及 PTY 收发、超时、取消和退出清理。模型、搜索、MCP 和 Docker 使用本地替身验证；没有调用付费模型 API，没有宣称真实外部服务已验证。

Linux/macOS 原生执行尚未验证。Linux 保留 bwrap/Landlock runner 选择，macOS 保留 Seatbelt 方案；无法使用限制后端时明确失败。Windows 仍为 partial enforcement：不限制读取/网络，Everyone ACE 和 NTFS 硬链接边界仍存在。

终端 desktop/preview 可选后端、旧独立 V4A patch 后端等原不可用功能仍明确不可用。现有 Pi 会话业务库保留；旧内核管道入口已移除。

查看 [实施说明](docs/capability-typescript-migration.md) 和 [源文件去向](docs/capability-ts-migration-map.json)。
