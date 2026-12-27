# 进程隔离与外部策略

[English](README.md) | 中文

内核为每个实例维护独立的上下文、句柄和租约。LP 的 `resources` 是申请上限。插件在 LP 里声明 `trusted` 会被拒绝。只有管理员配置的提供者能通过专用连接回答审核请求。

## 启用方式

默认不配置策略提供者。内核可以独立启动，进程只使用私有上下文和未共享的私有记忆。独立运行时，管理员可以通过 `policy.install` 在启动实例前指定授权范围。管理员也可用 `process.launch` 显式指定 `authority: "admin"` 注册独立授权的进程，必须遵守管理员上限，仅适用于无宿主启动命令的注册请求。

如需外部审核，先构建插件。管理员审核发布包后，用 `Get-FileHash plugins/sandbox.policy.lp -Algorithm SHA256` 获取摘要。在工作区 `.linope/sandbox.json` 中设置以下内容，换成实际的 64 位十六进制摘要。

```json
{
  "provider": { "id": "sandbox.policy", "sha256": "<已审核发布包的摘要>" },
  "mode": "workspace-write"
}
```

提供者名称可换。可选的 `ceiling` 包含 `id`、`version` 和 `resources`。应由管理员保护工作区配置、安装目录和共享依赖。重新构建后需重新核实摘要。提供者配置在内核启动时读取，首次启动 LP 进程时按需引导。

## 授权和撤销

- `process_policy.ts` 通过 `resolve` 统一审核初次申请、具体目标和复审。模式、敏感路径和允许操作来自 `sandbox.policy.lp` 的私有配置。可用 `profiles.subjects` 按实例、能力名或 `*` 限制资源。未配置该字段时使用全局模板。默认模板不会审查第三方程序的代码，运行不受信任的插件前应配置上限和主体规则。
- 进程申请 `stop` 时可以指定实例。尚未指定实例的 `id: "*"` 句柄不能直接终止进程。通过 `resource.request` 提交句柄、`operation: "stop"` 和目标 `instance_id`，审核后读取新句柄。重启后的目标需重新授权。
- 调用方有模型和工具权限时，适配器只处理本轮完整的单条写入命令。启动需要针对 `tools.write` 的 `process.start` 权限。调用需要 `tool.call`、匹配的工具和明确的 `constraints.paths`。内核在出队和落盘前复核。上下文调度器通过 LP 申请 `memory.read` 和 `memory.append`，未获批准时内核不写入对话记忆。
- 管理员用 `policy.show` 查看版本，向 `policy.install` 提交当前 `base_version` 和模式或范围。当前提供者可用 `policy.changed` 请求复核。无效或过期更新不会替换有效策略。生效时旧授权失效，内核重新审核存活实例，再通知进程刷新 `resource.list`。
- 提供者掉线时立即暂停它发放的授权，自动重启、复审。独立授权与私有记忆继续有效。恢复不会重放先前的写入或终止请求。运行时变更在当前内核内生效，重启内核前应把需保留的限制写入管理员配置。

## 边界

内核只控制经由内核访问的资源。原生程序直接访问宿主文件、网络或进程仍需要操作系统隔离。`sandbox-local/` 和 `sandbox-windows-acl/` 负责平台执行限制。无法表示已批准的范围时拒绝执行，不回退到无约束运行。已经完成的写入无法通过撤权撤回。
