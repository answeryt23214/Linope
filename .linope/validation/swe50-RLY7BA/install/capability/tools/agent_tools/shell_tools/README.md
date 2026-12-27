# shell_tools

English | [中文](README.cn.md)

All three Shell LPs request a read-only `workspace` and a `terminal`. Each call checks its working directory with `workspace.stat` and uses the current terminal handle for `open/send/read/close`. The kernel checks grants and session ownership. The platform sandbox runs the command. Command arguments cannot enable writes. Prefer `pwsh` on Windows, where restricted tokens may prevent WSL and Git Bash from starting.

Shell tools. Each `load` accepts kind `tool`. A string body for bash is treated as both `command` and `description`.

| Plugin | Schema name | Role |
|---|---|---|
| `pwsh_plugin.ts` | `pwsh` | Foreground commands via DeepSeek Harness 0.3.0-rc.4's `dsh-tool-pwsh` and `dsh-pwsh-local`. |
| `bash_plugin.ts` | `bash` | One `bash -c` process. The module has no `PLUGIN_NAME`. |
| `bash_persistent_plugin.ts` | `bash` | `PLUGIN_NAME` is `bash_persistent`. The schema name is `bash`. State survives across calls for that agent. |

One-shot calls require `command` and `description`. `timeoutMs` defaults to 120000. `workdir` is the working directory for that call. A non-zero exit is marked `[exit code: N]`. PowerShell uses DSH's foreground mode and output limits inside Linope's read-only sandbox. Bash supports `run_in_background: true` and retains the last 30000 characters of output.

## Model Experience

### Tool schema

#### What the model sees

The schema text says each one-shot call is a fresh process: working directory, variables, and functions do not carry over. Use `workdir` for the directory. Windows usage is in [`pwsh.prompt.md`](pwsh.prompt.md). Other systems use [`bash.prompt.md`](bash.prompt.md).

#### Token effect

A fixed schema while the tool is visible. The result combines stdout and stderr.

#### KV Cache effect

The schema is prefix-stable while the plugin is unchanged. Each result appends. A background job id is a short result. Later output is not pushed into the conversation by this plugin.

## Known Limitations and Deferred Work

- **`bash_persistent` publishes the schema name `bash`** — the same name `bash_plugin.ts` uses. `PLUGIN_NAME` on the persistent plugin is `bash_persistent`.
- **Bash background jobs stay inside the tool** — there is no separate tool here to read or stop that job.
- **`bash` has no `PLUGIN_NAME`** — discovery that keys on `PLUGIN_NAME` will not see `bash_plugin.ts`. `load` still dispatches the name `bash`.
