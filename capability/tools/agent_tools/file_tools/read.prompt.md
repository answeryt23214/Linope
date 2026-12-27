# tools.read

现在能够使用 read 工具读取 UTF-8 文本文件，并返回带行号的内容。不要使用 cat 这类 shell 命令。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.read
```

工具启动后，按下面的格式读取文件。把 `<pid>` 换成当前进程号，把 `<path>` 换成要读的路径：

```text
load tool <pid> -- {"file_path":"<path>","offset":1,"limit":2000}
```

## Parameters

- `file_path` (required): path to read.
- `offset`: 1-based first line. Defaults to 1.
- `limit`: maximum number of lines. Defaults to 2000.

## Notes

The default window is 2,000 lines or 50 KiB of line text. Use `next_offset` to continue. The line numbers in `content` are file line numbers. When a result is returned as a reference, the reference's own lines start at 1. For a known file range, call `read` directly with the file's `offset` and `limit`.
