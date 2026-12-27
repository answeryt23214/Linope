# tools.terminal_desktop

现在能够使用 terminal_desktop 工具，打开、写入、读取、中断和关闭由当前进程拥有的持久 PowerShell 会话。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.terminal_desktop
```

工具启动后，按下面的格式操作桌面终端。把 `<pid>` 换成当前进程号，并按动作填写参数：

```text
load tool <pid> -- {"action":"open","name":"main","cwd":"<directory>"}
```

## Parameters

- `action` (required): `open`, `send`, `read`, `list`, `close`, or `signal`.
- `cwd`: working directory for a new session.
- `name`: display name for a new session.
- `sessionId`: session id returned by open or list.
- `text`: one line to send. Used by `send`.

## Notes

Full-screen programs are not supported.
