> Current contract: Node.js 24, static TypeScript exports, explicit dependencies. Kernel and UI remain disconnected. See [capability API](../../../README.md).

# mcp

[English](README.md) | 中文

本进程只面向本机的 [MCPHub](https://github.com/samanhappy/mcphub)。服务器由 MCPHub 连接。本进程只列出并调用它已经提供的工具。

| 文件 | 职责 |
|---|---|
| `mcp_tool_manager_plugin.ts` | 通过 `load` 列出或调用网关工具 |
| `tools.mcp_tool_manager.lp` | 在 `resources` 中申请网络收发权限，在私有配置中保存默认网关地址 |

`load` 只接受 `kind: tool`。名字为空或 `list` 时，返回 MCPHub 正在提供的工具。其他名字则调用那个工具。能力名仍是 `tools.mcp_tool_manager`。

`discover_tools()` 返回同一份名单，只给这个插件自己的测试用。循环通过 `load tool` 发送 `list`。连接留在这个进程里。

第一批服务器是 `time` 和 `fetch`。它们登记在网关里，不在本目录。网关没开时，`load` 会说明 `MCPHub is not running`。
