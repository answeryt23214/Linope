# tools.pwsh

每次执行命令都会启动新的 PowerShell 进程。后台任务由启动它的工具 PID 管理。

## Call

先启动工具：

```text
process start tools.pwsh
```

把 `<pid>` 换成启动时返回的进程号。后续查询和取消都使用同一 PID。

```text
load tool <pid> -- {"name":"pwsh","arguments":{"description":"List files in the working directory","command":"Get-ChildItem"}}
load tool <pid> -- {"name":"job_list","arguments":{}}
load tool <pid> -- {"name":"job_output","arguments":{"job_id":"<jobId>","wait":true,"timeout_ms":30000}}
load tool <pid> -- {"name":"job_kill","arguments":{"job_id":"<jobId>","reason":"No longer needed"}}
```

## Parameters

- `pwsh` 需要简短的 `description` 和 `command`。用 `workdir` 选择目录，相对路径从工作区解析。
- `timeoutMs` 控制前台等待时间，默认 120000 毫秒，上限 600000 毫秒。到期仍在运行的命令通常转入后台并返回 `jobId` 和已产生的输出。任务无法注册时，前台命令到期会终止。
- `run_in_background: true` 会立即返回 `jobId`，没有前台时限。
- `job_list` 查看任务。`job_output` 读取上次读取后的新输出，默认不等待。只有需要等待结果时才设置 `wait: true`，默认等待 30000 毫秒，`timeout_ms` 上限为 600000 毫秒。等待结束时任务可能仍在运行。
- 跟踪返回的任务 ID，避免重复执行。交付前用 `job_output` 确认所需任务已完成，用 `job_kill` 停止不需要的任务。工具进程退出后任务不可继续查询。

## Notes

非零退出码会显示为 `[exit code: N]`。Windows 强制终止进程时可能只显示 `[exit code: 1]`。收到后台任务 ID 仅表示命令已提交。
