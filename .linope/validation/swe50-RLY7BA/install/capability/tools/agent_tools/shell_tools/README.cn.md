# shell_tools

[English](README.md) | 中文

三个 Shell LP 都申请只读的 `workspace` 和 `terminal` 资源。每次调用通过 `workspace.stat` 确认工作目录，使用本次请求的终端句柄进行 `open/send/read/close`。内核管理授权和会话归属，平台沙箱负责运行命令。命令不能通过参数提升写权限。Windows 优先用 `pwsh`，受限令牌可能阻止 WSL 或 Git Bash 启动。

Shell 工具。每次 `load` 接受种类 `tool`。bash 的字符串正文同时当作 `command` 和 `description`。

| 插件 | Schema 名 | 职责 |
|---|---|---|
| `pwsh_plugin.ts` | `pwsh` | 通过 DeepSeek Harness 0.3.0-rc.4 的 `dsh-tool-pwsh` 和 `dsh-pwsh-local` 前台执行命令。 |
| `bash_plugin.ts` | `bash` | 一个 `bash -c` 进程。该模块没有 `PLUGIN_NAME`。 |
| `bash_persistent_plugin.ts` | `bash` | `PLUGIN_NAME` 是 `bash_persistent`。schema 名是 `bash`。状态在该代理的多次调用之间保留。 |

一次性调用需要 `command` 和 `description`。`timeoutMs` 默认 120000。`workdir` 是那次调用的工作目录。非零退出标成 `[exit code: N]`。PowerShell 使用 DSH 的前台模式和输出限制，命令仍经过 Linope 的只读沙箱。Bash 支持 `run_in_background: true`，输出保留最后 30000 个字符。

## 模型体验

### 工具 schema

#### 模型看到什么

schema 文本说每次一次性调用都是一个新进程：工作目录、变量和函数不会带过去。用 `workdir` 指定目录。Windows 用法在 [`pwsh.prompt.md`](pwsh.prompt.md)。其他系统使用 [`bash.prompt.md`](bash.prompt.md)。

#### Token 影响

工具可见时是一份固定 schema。结果包含 stdout 和 stderr。

#### KV Cache 影响

插件不变时 schema 的前缀稳定。每次结果都追加。后台作业 id 是一条短结果。后来的输出不会被这个插件推进对话。

## 已知限制与暂缓事项

- **`bash_persistent` 公布的 schema 名是 `bash`** — 与 `bash_plugin.ts` 使用的名字相同。持久插件上的 `PLUGIN_NAME` 是 `bash_persistent`。
- **Bash 后台作业留在工具内部** — 这里没有单独的工具去读或停止那个作业。
- **`bash` 没有 `PLUGIN_NAME`** — 按 `PLUGIN_NAME` 查找的发现看不到 `bash_plugin.ts`。`load` 仍然按名字 `bash` 分发。
