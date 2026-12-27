> Current contract: Node.js 24, static TypeScript exports, explicit dependencies. Kernel and UI remain disconnected. See [capability API](../../README.md).

# agent_tools/ — 面向模型的工具

[English](README.md) | 中文

每个目录是一族插件。插件在源 LP 的 `resources` 中声明静态资源申请。TypeScript 入口提供 `load`，通常还有 `tool_schemas()`。用法说明见对应的 `*.prompt.md`。

| 目录 | 职责 |
|---|---|
| [`file_tools/`](file_tools/README.cn.md) | 读、写、编辑、搜索和图片文件 |
| [`shell_tools/`](shell_tools/README.cn.md) | 一次性 shell 和持久 shell |
| [`terminal_tools/`](terminal_tools/README.cn.md) | 持久终端会话和桌面窗格 |
| [`code_tools/`](code_tools/README.cn.md) | 运行一个调用其他工具的 TypeScript/JavaScript 程序 |
| [`web_search_tools/`](web_search_tools/README.cn.md) | 按提供者的网页搜索 |
| [`interaction_tools/`](interaction_tools/README.cn.md) | 向用户提一个问题 |
