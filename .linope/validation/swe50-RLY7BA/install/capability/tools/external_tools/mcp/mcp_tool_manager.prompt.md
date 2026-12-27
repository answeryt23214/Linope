# tools.mcp_tool_manager

现在能够使用 mcp_tool_manager 工具，列出或调用本地 MCPHub 上的工具。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.mcp_tool_manager
```

工具启动后，先按下面的格式列出 hub 上的工具。把 `<pid>` 换成当前进程号：

```text
load tool <pid> -- {"name":"list"}
```

需要调用某个 MCP 工具时，按下面的格式输出：

```text
load tool <pid> -- {"name":"<mcp tool>","arguments":{}}
```

## Parameters

- `name`: `list` or empty lists the hub tools. Any other name calls that tool.
- `arguments`: object passed to the MCP tool.

## Notes

If the hub is not running, the result says `MCPHub is not running`.
