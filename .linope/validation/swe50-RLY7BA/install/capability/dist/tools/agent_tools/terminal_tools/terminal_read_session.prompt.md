# tools.terminal_read_session

现在能够使用 terminal_read_session 工具，读取持久终端里保留的一页输出，并且不会发送输入。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.terminal_read_session
```

工具启动后，按下面的格式读取输出。把 `<pid>` 换成当前进程号，并填入会话号：

```text
load tool <pid> -- {"sessionId":"<id>","offset":0,"count":500}
```

## Parameters

- `sessionId` (required)
- `offset`: newest-relative line offset. Defaults to 0.
- `count`: requested line count. Defaults to 500; backend caps apply.

## Notes

The schema name is `terminal_read`.
