# Rust 内核迁移历史

早先版本以提交 `b6263ff6` 的 Python 内核为行为参考，在原目录完成 Rust 替换。资源键、token、存储格式等固定数据继续用于内核机制测试。

此前的会话、Python 插件桥和前端协议已在本轮删除。旧连接集成测试退役，旧门禁/启动命令不再适用。当前状态和可复现命令见 [TypeScript 迁移实施说明](capability-typescript-migration.md)。

[kernel-python-test-map.json](kernel-python-test-map.json) 保留历史行为组清单，属于旧迁移记录，不代表当前连接功能或覆盖率。当前 Rust 测试由 Cargo 实际发现；独立 CLI 测试在 `kernel/command/tests/test_offline.rs`。
