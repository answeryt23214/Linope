# pi/ — 接入 Pi 的代理循环

[English](README.md) | 中文

使用 [Pi](https://github.com/earendil-works/pi) 是为了验证 Linope 内核的灵活性与通用性，验证内核工程范式的可行性。

Pi 是一份已经存在的循环 capability。它自己持有工具循环、扩展和会话记录。问模型时仍写出 `model use` 和 `model run`。当前调度器不再执行这个进程交出的命令。`load message` 不会把句子送进这个进程。

| 文件 | 职责 |
|---|---|
| [`main.mjs`](main.mjs) | 一个 capability 进程。Pi 要问模型时，写成 `model use` 和 `model run` |
| [`loop.mjs`](loop.mjs) | 打开一次 Pi 会话。工具执行、扩展和会话记录是 Pi 的。模型请求由调用方提供 |
| [`linope.json`](linope.json) | 启动声明。名字是 `context_scheduler_pi`。命令是 `node capability/context_scheduler/pi/main.mjs` |

进程、资源和命令在 [`kernel/`](../../../kernel/README.cn.md)。
