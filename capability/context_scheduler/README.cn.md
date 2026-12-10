# context_scheduler — 对话进程

[English](README.md) | 中文

这个进程保住一份记忆。它决定一次 `with model` 带上哪些提示词和问题，再通过 `model run` 交给模型核。内核的 `turn` 只负责排队和领核。

命令名单仍在 [`kernel/communication/page.rs`](../../kernel/communication/page.rs)。这一轮不装那一页。

| 文件 | 职责 |
|---|---|
| [`seat_plugin.py`](seat_plugin.py) | 对话进程入口。`load` 读自己的记忆，装好提示词和问题，再用 `model run` 去问 |
| [`kernel_scheduler_plugin.py`](kernel_scheduler_plugin.py) | 工具进程。`process start context_scheduler.kernel_scheduler` 拉起它。`load tool` 把地址交给它，它返回收短后的选择器和提示。它不在进程里调用 `show` |
| [`kernel_scheduler.py`](kernel_scheduler.py) | 把选择器收成最多 6 行。超出时给出提示 |
| [`linope.json`](linope.json) | 启动声明。命令是 `python -m capability.program capability/context_scheduler/seat_plugin.py` |

进程、资源和命令在 [`kernel/`](../../kernel/README.cn.md)。
