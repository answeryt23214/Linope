# tools.edit

现在能够使用 edit 工具，在已有 UTF-8 文件里把字面量 `old_string` 替换成 `new_string`。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.edit
```

工具启动后，按下面的格式修改文件。把 `<pid>` 换成当前进程号，并填入路径、原文和替换文本：

```text
load tool <pid> -- {"file_path":"<path>","old_string":"<old text>","new_string":"<new text>","replace_all":false}
```

## Parameters

- `file_path` (required)
- `old_string` (required): exact text to replace.
- `new_string` (required): replacement text. Empty deletes the match.
- `replace_all`: replace every match. Defaults to false; then `old_string` must occur exactly once.

## Notes

Read the file first, unless you created or edited it earlier in this session. If the old text occurs more than once, write a more specific `old_string` or set `replace_all` to true.

## apply_patch

The same PID also provides `apply_patch`. Use one file per call. Send independent files as parallel calls in the same turn. The patch header must match `file_path`. Combine separate hunks for one file in one update. Read the file before updating it. Add File creates a new file exclusively. Delete and move are unsupported.

```text
load tool <pid> -- {"name":"apply_patch","arguments":{"file_path":"sample.txt","input":"*** Begin Patch\n*** Update File: sample.txt\n@@\n-old\n+new\n*** End Patch"}}
```
