# tools.terminal_open

现在能够使用 terminal_open 工具创建一个持久、按所有者隔离的终端会话。当 shell 或 REPL 状态需要跨多次调用保留时，使用这个工具。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.terminal_open
```

工具启动后，按下面的格式打开会话。把 `<pid>` 换成当前进程号，并按需填写名称和目录：

```text
load tool <pid> -- {"type":"shell","name":"main","cwd":"<directory>"}
```

## Parameters

- `type` (required): registered backend type, usually `shell`.
- `name`: owner-local display name such as `main` or `gdb`.
- `cwd`: initial working directory. Defaults to the workspace root.
