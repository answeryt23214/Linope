# 服务组

[English](README.md) | 中文

`service start <pid> ...` 校验每个业务进程已就绪并排除重复成员。`collection.rs` 将组编号、逻辑 PID 和实例 ID 写入 `.linope/services.json`。

`service load <id> -- <正文>` 由 [service.rs](../command/service.rs) 从当前代次仍然就绪的成员中选取 PID 最小的实例。进程退出时移除绑定。重启后历史组保留在磁盘上，新进程即使获得相同 PID 也不会接收旧组的消息。
