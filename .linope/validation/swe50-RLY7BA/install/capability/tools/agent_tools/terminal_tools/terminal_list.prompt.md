# tools.terminal_list

现在能够使用 terminal_list 工具，列出当前 agent 拥有的持久终端会话。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.terminal_list
```

工具启动后，按下面的格式列出会话。把 `<pid>` 换成当前进程号：

```text
load tool <pid> -- {}
```

## Parameters

None.
