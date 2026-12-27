# tools.terminal_signal

现在能够使用 terminal_signal 工具，向持久终端当前前台进程组发送允许的信号。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.terminal_signal
```

工具启动后，按下面的格式发送信号。把 `<pid>` 换成当前进程号，并填入会话号和信号名：

```text
load tool <pid> -- {"sessionId":"<id>","signal":"SIGINT"}
```

## Parameters

- `sessionId` (required)
- `signal` (required): `SIGINT`, `SIGTERM`, `SIGKILL`, `SIGTSTP`, or `SIGHUP`.

## Notes

Shell-targeted SIGKILL is rejected; use `tools.terminal_close_session`.
