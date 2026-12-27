# tools.terminal_close_session

现在能够使用 terminal_close_session 工具关闭一个持久终端，并等到它捕获到的所属进程树退出。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.terminal_close_session
```

工具启动后，按下面的格式关闭会话。把 `<pid>` 换成当前进程号，并填入会话号：

```text
load tool <pid> -- {"sessionId":"<id>"}
```

## Parameters

- `sessionId` (required)

## Notes

The schema name is `terminal_close`. Use this instead of sending SIGKILL to the shell.
