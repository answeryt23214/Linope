# 工作区内核命令

[English](README.md) | 中文

原生 CLI、TUI 和 Electron 使用工作区的 `.linope/kernel.json` 发现服务。首次业务命令可自动启动内核。`serve` 持有工作区独占锁，`status`、`stop` 不会启动内核。关闭界面后内核继续运行。

管理会话通过文件邮箱发送 `command.execute`，参数使用 `text` 或 `argv` 中的一种。`grammar/` 解析命令，`kernel/runtime` 里的 `KernelRuntime` 协调执行。连接重试只在业务提交前进行。重连后从 `kernel.snapshot` 恢复，再按序号读取 `kernel.events`。

| 命令 | 行为 |
|---|---|
| `create <path> [-- name=value]`、`load env <path>` | [创建文件或加载工作区凭据](file/README.cn.md) |
| `process start <capability>`、`process list`、`process show <pid>`、`process stop <pid>` | [管理真实进程，查看授权记忆](process/README.cn.md) |
| `load tool <pid> with model -- <问题>` | 进程返回后调用模型，内核接续工具调用。省略 `with model` 或使用 `no model` 直接返回进程结果 |
| `load tool <pid> forever -- rules.md`、`load tool <pid> for 30m -- temp.txt` | [向当前实例加载动态系统提示词](process/README.cn.md) |
| `memory backend`、`memory backend memory`、`memory backend local --path <目录>` | 查询或设置记忆后端，切换前须停止进程 |
| `model list`、`model use <能力>`、`model cores <数量>`、`model run -- <正文>` | 查看、配置模型。`model run` 只推理一次，原样返回工具请求 |
| `service start <pid> ...`、`service load <id> -- <正文>` | [创建服务组并向活跃成员发送消息](../services/README.cn.md) |
| `log [pid]`、`process trace <pid>` | 查询已有的日志或活动记录 |
| `resource serve`、`resource stop` | [管理本机资源页服务](resource/README.cn.md) |

原生 CLI 的工作区取自 `LINOPE_WORKSPACE` 或当前目录。`LINOPE_ROOT` 指定安装目录。工作区连接失败会返回错误。
