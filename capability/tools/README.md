> Current contract: Node.js 24, static TypeScript exports, explicit dependencies. Kernel and UI remain disconnected. See [capability API](../README.md).

# tools/ — agent tools and external tool hosts

English | [中文](README.cn.md)

Tools are capability plugins. A process loads one plugin. `load` accepts kind `tool` and a mapping body. Declare static resource requests only in the source LP's `resources` array. Use an empty array when no resources are needed.

The kernel reads the LP and applies the existing policy. Tools use the granted handles and operations. For example, `tools.read` requests only `read` on `workspace`. Tool bindings and sandbox restrictions still apply.

| Directory | Role |
|---|---|
| [`agent_tools/`](agent_tools/README.md) | File, shell, terminal, code, web, and user-question tools |
| [`external_tools/`](external_tools/README.md) | MCP client plugins and the plugin-convention CI |
