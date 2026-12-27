# tools.str_replace_editor

现在能够使用 str_replace_editor 工具查看、创建、替换或插入文件内容，也可以查看目录。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.str_replace_editor
```

工具启动后，按下面的格式调用。把 `<pid>` 换成当前进程号，把 `<path>` 换成文件或目录路径：

```text
load tool <pid> -- {"command":"view","path":"<path>"}
```

## Parameters

- `command` (required): `view`, `create`, `str_replace`, or `insert`.
- `path` (required): file or directory.
- `file_text`: required by `create`.
- `old_str`: required by `str_replace`; must match exactly once unless the context is unique.
- `new_str`: replacement or insert text.
- `insert_line`: required by `insert`; `new_str` is inserted after this line.
- `view_range`: optional `[start, end]` for `view`. Indexing starts at 1. `[start, -1]` shows through the end.

## Notes

`create` fails when the path already exists as a file. If `path` is a directory, `view` lists non-hidden entries up to 2 levels deep.
