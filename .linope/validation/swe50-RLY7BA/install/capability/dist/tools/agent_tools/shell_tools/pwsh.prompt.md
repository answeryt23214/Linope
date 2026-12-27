# tools.pwsh

现在能够使用 pwsh 工具执行 PowerShell 命令，并返回 stdout 和 stderr。每次调用都是一个新进程。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.pwsh
```

工具启动后，按下面的格式执行命令。把 `<pid>` 换成当前进程号，并填入命令和简短说明：

```text
load tool <pid> -- {"command":"<command>","description":"<5 to 10 words>"}
```

## Parameters

- `command` (required)
- `description` (required): 5 to 10 words.
- `workdir`: relative to the working directory. Use this instead of `cd`.
- `timeoutMs`: timeout in milliseconds.

## Notes

A non-zero exit is marked `[exit code: N]`. Find out why it failed before continuing. On Windows, a killed process ends with `[exit code: 1]` and no signal marker. State is not kept between calls. Commands run in the foreground. Use timeoutMs to bound the wait.
