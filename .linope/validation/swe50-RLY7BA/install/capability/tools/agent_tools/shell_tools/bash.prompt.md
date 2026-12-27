# tools.bash

现在能够使用 bash 工具执行 bash 命令，并返回 stdout 和 stderr。每次调用都是一个新进程。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.bash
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
- `run_in_background`: return a job id immediately.

## Notes

Check the `[exit code: N]` marker on every result, and find out why it failed before continuing. State is not kept between calls. There is no separate tool to read or stop a background job.
