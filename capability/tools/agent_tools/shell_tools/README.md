# shell_tools

English | [中文](README.cn.md)

All three Shell LPs check the working directory with the read-only `workspace` handle and verify `open/send/read/close` on the current `terminal` handle. Each command uses the sandbox mode and roots granted by the kernel for that request. Changing the working directory cannot expand the writable roots.

`read-only` and `workspace-write` use the platform sandbox. A missing or invalid mode, an unsupported grant or an unavailable sandbox prevents launch. Only an explicit `danger-full-access` grant skips confinement. Prefer `pwsh` on Windows. The [Windows ACL backend](../../../sandbox/sandbox-windows-acl/README.md) restricts writes and still allows reads outside the workspace when the user account has access.

Shell tools. Each `load` accepts kind `tool`. A string body for bash is treated as both `command` and `description`.

| Plugin | Schema name | Role |
|---|---|---|
| `pwsh_plugin.ts` | `pwsh`, `job_list`, `job_output`, `job_kill` | DeepSeek Harness 0.3.0-rc.4 PowerShell executor and job controls. |
| `bash_plugin.ts` | `bash` | Foreground commands via DeepSeek Harness 0.3.0-rc.4's `dsh-tool-bash` and `dsh-bash-local`. `PLUGIN_NAME` is `bash`. |
| `bash_persistent_plugin.ts` | `bash` | `PLUGIN_NAME` is `bash_persistent`. The schema name is `bash`. State survives across calls for that agent. |

PowerShell waits 120 seconds by default, with `timeoutMs` capped at 600000 ms. DSH promotes registered commands to background jobs when the wait expires. Use `run_in_background` to return immediately. If registration fails, the foreground executor terminates the command on expiry. Each tool instance owns its registry. Use the same PID to list jobs, read incremental output or request cancellation. Stopping the instance disposes its jobs. Linope collects results through these tools without starting a DSH session.

Bash waits for completion or cancellation by default. One-shot PowerShell and Bash calls require `command` and `description`. Use `workdir` to select a directory for that call. A non-zero exit is marked `[exit code: N]`.

## Model Experience

### Tool schema

#### What the model sees

The schema text says each one-shot call is a fresh process: working directory, variables, and functions do not carry over. Use `workdir` for the directory. Windows usage is in [`pwsh.prompt.md`](pwsh.prompt.md). Other systems use [`bash.prompt.md`](bash.prompt.md).

#### Token effect

A fixed schema while the tool is visible. The result combines stdout and stderr.

#### KV Cache effect

The schema is prefix-stable while the plugin is unchanged. Each result appends.

## Known Limitations and Deferred Work

- The Windows restricted token can prevent WSL from starting or Git Bash from creating a signal pipe. Both Bash tools keep the restrictions on failure. Use `pwsh` under the same grant in this case.
- **`bash_persistent` publishes the schema name `bash`** — the same name `bash_plugin.ts` uses. `PLUGIN_NAME` on the persistent plugin is `bash_persistent`.
- **One-shot Bash stays in the foreground** — this composition does not mount DSH job tools, so `run_in_background` is disabled.
