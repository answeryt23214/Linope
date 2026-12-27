# shell_tools

[English](README.md) | 中文

三个 Shell LP 都通过只读的 `workspace` 句柄检查工作目录，并核验本次请求的 `terminal` 句柄是否允许 `open/send/read/close`。命令使用内核随请求下发的沙箱模式和授权根目录。切换工作目录不会扩大写入范围。

`read-only` 和 `workspace-write` 使用平台沙箱。缺少有效模式、无法执行授权限制或沙箱不可用时，命令不会启动。只有明确授权 `danger-full-access` 才能跳过平台沙箱。Windows 优先使用 `pwsh`。[Windows ACL 后端](../../../sandbox/sandbox-windows-acl/README.cn.md) 限制写入，仍允许读取系统账户可读的工作区外文件。

Shell 工具。每次 `load` 接受种类 `tool`。bash 的字符串正文同时当作 `command` 和 `description`。

| 插件 | Schema 名 | 职责 |
|---|---|---|
| `pwsh_plugin.ts` | `pwsh`、`job_list`、`job_output`、`job_kill` | 复用 DeepSeek Harness 0.3.0-rc.4 的 PowerShell 执行器和任务管理工具。 |
| `bash_plugin.ts` | `bash` | 通过 DeepSeek Harness 0.3.0-rc.4 的 `dsh-tool-bash` 和 `dsh-bash-local` 前台执行命令。`PLUGIN_NAME` 是 `bash`。 |
| `bash_persistent_plugin.ts` | `bash` | `PLUGIN_NAME` 是 `bash_persistent`。schema 名是 `bash`。状态在该代理的多次调用之间保留。 |

PowerShell 默认前台等待 120 秒，`timeoutMs` 上限为 600000 毫秒。DSH 已登记的命令到期转入后台，也可以用 `run_in_background` 立即返回。任务登记失败时，前台执行器会在到期时终止命令。任务表按工具实例隔离。用原 PID 列出任务、读取增量输出或请求取消。停止该实例会清理它的任务。Linope 通过工具调用收集结果，不启动 DSH 会话。

Bash 默认等待命令结束或取消。一次性 PowerShell 和 Bash 调用需要 `command` 和 `description`。`workdir` 指定该次调用的工作目录。非零退出标成 `[exit code: N]`。

## 模型体验

### 工具 schema

#### 模型看到什么

schema 文本说每次一次性调用都是一个新进程：工作目录、变量和函数不会带过去。用 `workdir` 指定目录。Windows 用法在 [`pwsh.prompt.md`](pwsh.prompt.md)。其他系统使用 [`bash.prompt.md`](bash.prompt.md)。

#### Token 影响

工具可见时是一份固定 schema。结果包含 stdout 和 stderr。

#### KV Cache 影响

插件不变时 schema 的前缀稳定。每次结果都追加。

## 已知限制与暂缓事项

- Windows 受限令牌可能阻止 WSL 启动或 Git Bash 创建信号管道。两种 Bash 工具都不会自动放宽权限重试。遇到这种情况请使用同一授权模式下的 `pwsh`。
- **`bash_persistent` 公布的 schema 名是 `bash`** — 与 `bash_plugin.ts` 使用的名字相同。持久插件上的 `PLUGIN_NAME` 是 `bash_persistent`。
- **一次性 Bash 只在前台运行** — 当前组合没有挂载 DSH 的 job 工具，因此关闭了 `run_in_background`。
