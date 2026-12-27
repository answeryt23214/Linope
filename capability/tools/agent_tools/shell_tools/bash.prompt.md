# tools.bash

现在能够使用 bash 工具执行 bash 命令，并返回 stdout 和 stderr。每次调用都是一个新进程。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

缺少可复用实例时，调用 `process_start`，参数 `capability` 为 `tools.bash`。启动成功后使用返回的 `pid`。

然后调用 `bash`。把 `<pid>` 换成当前进程号，并先写说明再写命令：

```text
bash({"pid":<pid>,"with_model":true,"description":"<5 to 10 words>","command":"<command>"})
```

## Parameters

- `pid` (required): ready process id from `process_list` or `process_start`.
- `with_model` (required): true to return the result to the model.
- `description` (required): 5 to 10 words, active voice.
- `command` (required): the bash command.
- `workdir`: relative to the working directory. Use this instead of `cd`.
- Omit `timeoutMs` to wait until the command finishes or is cancelled. Explicit timeouts are capped at 600000 ms.

## Notes

Execute a bash command (`bash -c`) and return its stdout/stderr. Each call runs in a fresh shell; pass `workdir` instead of using `cd`. Long output is truncated to its tail; the full output is saved to a file whose path is reported when available. Before any delete or move, verify that the resolved absolute target path is the intended one; never run it against a computed path you have not checked. An unset variable expands to an empty string, so guard variables in such paths with `${VAR:?}`. Check the `[exit code: N]` marker on every bash result; investigate failures before moving on. Commands run in the foreground. Use `timeoutMs` to bound the wait.
