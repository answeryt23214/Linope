# Workspace kernel commands

English | [中文](README.cn.md)

The native CLI, TUI and Electron discover the resident kernel on loopback and authenticate with the persistent workspace key (`.linope/access.key`). A first business command can start it. `serve` holds the workspace lock. `status` and `stop` only contact an existing service. Closing a client leaves the kernel running.

An administrator sends `command.execute` over the authenticated session with either `text` or `argv`. `grammar/` parses the command, and `KernelRuntime` in `kernel/runtime` coordinates execution. Clients retry discovery before submission. After a disconnect they restore `kernel.snapshot` and resume `kernel.events` from its cursor.

| Command | Effect |
|---|---|
| `create <path> [-- name=value]`, `load env <path>` | [Create a file or load workspace credentials](file/README.md) |
| `process start <capability>`, `process list`, `process show <pid>`, `process stop <pid>` | [Manage processes and inspect authorized memory](process/README.md) |
| `load tool <pid> with model -- <question>` | Send the result to the model and continue native calls. Omit `with model` or use `no model` to get the process result directly |
| `load tool <pid> forever -- rules.md`, `load tool <pid> for 30m -- temp.txt` | [Import system prompts for the current instance](process/README.md) |
| `memory backend`, `memory backend memory`, `memory backend local --path <folder>` | Inspect the backend or change it while no processes are running |
| `model list`, `model use <capability>`, `model cores <count>`, `model run -- <body>` | Inspect or configure a model. `model run` returns one turn including any unexecuted tool calls |
| `service start <pid> ...`, `service load <id> -- <body>` | [Group live instances and send to a member](../services/README.md) |
| `log [pid]`, `process trace <pid>` | Read existing logs and activity records |
| `resource serve`, `resource stop` | [Manage the local resource server](resource/README.md) |

The native CLI uses `LINOPE_WORKSPACE` or its current directory. `LINOPE_ROOT` specifies the installation. A failed connection returns an error.
