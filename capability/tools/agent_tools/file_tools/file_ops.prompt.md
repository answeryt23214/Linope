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
- `patch`: always supply `path`. `mode: "replace"` uses DSH `edit` with `old_string`, `new_string`, and optional `replace_all`. `mode: "patch"` uses DSH `apply_patch`: put one Add File or Update File operation in `patch`, wrapped in `*** Begin Patch` and `*** End Patch`. The patch path must match `path`. Moves and deletes are not supported.
- `search_files`: `target: "content"` uses DSH `grep` with a ripgrep regex in `pattern`. `output_mode` can be `content`, `files_only`, or `count`. `target: "files"` uses DSH `glob` with a pattern such as `**/*.ts`, newest first. Both accept `path`, `file_glob`, `limit`, and a zero-based `offset`.

## Notes

The JSON body must include `name` and `arguments`. Use `tools.read_image` for images.
