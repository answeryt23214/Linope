> Current contract: Node.js 24, static TypeScript exports, explicit dependencies. Kernel and UI remain disconnected. See [capability API](../README.md).

# tools/ — 代理工具与外部工具宿主

[English](README.md) | 中文

工具是能力插件。一个进程加载一个插件。`load` 接受种类 `tool` 和一个映射正文。工具的静态资源申请只维护在源 LP 的 `resources` 中。无需申请资源时使用空数组。

内核读取 LP 并按现有策略授予权限。工具使用获批的句柄和操作。例如 `tools.read` 只申请 `workspace` 的 `read` 操作。工具绑定和沙箱限制仍然生效。

| 目录 | 职责 |
|---|---|
| [`agent_tools/`](agent_tools/README.cn.md) | 文件、shell、终端、代码、网页和向用户提问的工具 |
| [`external_tools/`](external_tools/README.cn.md) | MCP 客户端插件和插件约定的 CI |
