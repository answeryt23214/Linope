# tools.find

用 `find` 列目录或按文件名查找文件。搜索文件内容请调用 `grep`。

## Call

先运行 `process start tools.find`。将下方的 `<pid>` 换成返回的进程号。

列出目录的直接子项，返回名称和类型。

```text
load tool <pid> -- {"path":"src"}
```

按路径模式查找文件，按修改时间从新到旧返回最多 100 条路径。

```text
load tool <pid> -- {"path":"src","pattern":"**/*.ts"}
```

## Parameters

- `path` 默认为工作目录。
- 省略 `pattern` 时只列一层。指定时必须是非空的 glob 模式。`*.ts` 可匹配任意深度的文件名。
