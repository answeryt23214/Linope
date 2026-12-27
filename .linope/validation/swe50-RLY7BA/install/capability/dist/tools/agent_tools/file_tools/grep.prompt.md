# tools.grep

现在能够使用 grep 工具，用正则表达式搜索文件内容。不要使用 shell 的 grep 或 rg。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.grep
```

工具启动后，按下面的格式搜索内容。把 `<pid>` 换成当前进程号，把 `<regex>` 换成要查的正则：

```text
load tool <pid> -- {"pattern":"<regex>","path":"<path>","include":"<glob>"}
```

## Parameters

- `pattern` (required): regular expression.
- `path`: file or directory. Omitted means the working directory.
- `include`: one glob filter, such as `*.ts`.

## Notes

Results include up to 250 matching lines grouped by path. Narrow the search with `path` or `include`. Use ripgrep regular expressions. Use `tools.read` with file line numbers for surrounding context.
