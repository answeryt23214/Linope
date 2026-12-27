# tools.file_ops

现在能够使用 file_ops 工具完成读、写、修补和搜索文件。单项工具已经够用时，优先使用单项工具。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.file_ops
```

工具启动后，按下面的格式调用。把 `<pid>` 换成当前进程号，并在正文里写明操作名和参数：

```text
load tool <pid> -- {"name":"read_file","arguments":{"path":"<path>","offset":1,"limit":500}}
```

## Operations

- `read_file`: `path` required. `offset` defaults to 1. `limit` defaults to 500, max 2000.
- `write_file`: `path` and `content` required.
- `patch`: `mode` is `replace` or `patch`. Replace needs `path`, `old_string`, and `new_string`. `replace_all` defaults to false.
- `search_files`: `pattern` required. `target` is `content` or `files`. Optional `path`, `file_glob`, `limit`, `offset`, `output_mode`, `context`.

## Notes

The JSON body must include `name` and `arguments`. Use `tools.read_image` for images.
