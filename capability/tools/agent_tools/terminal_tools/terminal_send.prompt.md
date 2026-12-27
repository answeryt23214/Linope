# tools.terminal_send

现在能够使用 terminal_send 工具，向持久终端发送文本。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.terminal_send
```

工具启动后，按下面的格式发送文本。把 `<pid>` 换成当前进程号，并填入会话号和要发送的内容：

```text
load tool <pid> -- {"sessionId":"<id>","text":"<line>"}
```

## Parameters

- `sessionId` (required): id from `terminal_open` or `terminal_list`.
- `text` (required): UTF-8 text to write.
- `submit`: submit Enter after text. Defaults to true. Set false for control characters or incomplete REPL input.
- `run_in_background`: return a job id immediately.

## Notes

By default the call waits for a prompt, stdin wait, output silence, timeout, or session exit. There is no separate tool to read or stop a background job.
