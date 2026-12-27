> Current contract: Node.js 24, static TypeScript exports, explicit dependencies. Kernel and UI remain disconnected. See [capability API](../../../README.md).

# mcp

English | [中文](README.cn.md)

One tool process in front of a local [MCPHub](https://github.com/samanhappy/mcphub). MCPHub connects the servers. This process only lists and calls the tools that hub is serving.

| File | Role |
|---|---|
| `mcp_tool_manager_plugin.ts` | Lists or calls hub tools through `load` |
| `tools.mcp_tool_manager.lp` | Requests network send and receive in `resources` and stores the default hub URL in private configuration |

`load` accepts `kind: tool`. An empty name or `list` returns the tools MCPHub is serving. Any other name calls that tool. The capability name stays `tools.mcp_tool_manager`.

`discover_tools()` returns that same list for this plugin's own tests. The loop asks for it with `load tool` and the name `list`. The connection stays in this process.

The first servers are `time` and `fetch`. They are registered in the hub, not in this directory. If the hub is not running, `load` says `MCPHub is not running`.
