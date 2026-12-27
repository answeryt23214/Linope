# tools.bash_persistent

现在能够使用 bash_persistent 工具，在持久 bash 里执行命令。当前目录和已导出的变量会在这个 agent 的多次调用之间保留。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.bash_persistent
```

工具启动后，按下面的格式执行命令。把 `<pid>` 换成当前进程号，把 `<command>` 换成要执行的命令：

```text
load tool <pid> -- {"command":"<command>"}
```

## Parameters

- `command` (required): the bash command. A relative path is preferred.

## Notes

The schema name is `bash`, the same as one-shot `tools.bash`. Prefer `tools.bash` when state must not carry over.
