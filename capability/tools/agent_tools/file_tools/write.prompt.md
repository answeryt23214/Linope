# tools.write

现在能够使用 write 工具创建文件，或整份替换已有文件的内容。已有文件会被覆盖。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.write
```

工具启动后，按下面的格式写入文件。把 `<pid>` 换成当前进程号，把 `<path>` 换成要写的路径，把 `<full text>` 换成完整正文：

```text
load tool <pid> -- {"file_path":"<path>","content":"<full text>"}
```

## Parameters

- `file_path` (required): path to write.
- `content` (required): full UTF-8 text.

## Notes

Read the file first when it already exists. Prefer `tools.edit` for a local change.
