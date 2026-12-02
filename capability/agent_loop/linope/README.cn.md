# linope/ — 对话进程

[English](README.md) | 中文

这个进程保住一份记忆和一份工具名单。一轮对话不在这里转。以前那个自己转圈的循环已经不在。

用户的一句落到这个进程的 task 上。程序计数器决定下一步是问模型还是跑工具。刚做完的那一步，最终结果写在寄存器 `result` 里。没有命令，这一轮结束，结果写成 `model`。页上的一行命令把计数器改成 `wait_tool`，跑完写成 `tool`，计数器回到 `ask_model`。

调度在 [`kernel/scheduler/llm_scheduler`](../../../kernel/scheduler/llm_scheduler/README.cn.md)。这一页的命令在 [`kernel/communication/page.py`](../../../kernel/communication/page.py)。配置里点了名、表里却没有 schema 的工具，不进这一页。

| 文件 | 职责 |
|---|---|
| [`../seat_plugin.py`](../seat_plugin.py) | 对话进程入口。它接受 `load`，不决定下一步 |
| [`../kernel_scheduler_plugin.py`](../kernel_scheduler_plugin.py) | 工具进程。`process start agent_loop.kernel_scheduler` 拉起它。`load tool` 把地址交给它，它返回收短后的选择器和提示。它不在进程里调用 `show` |
| [`kernel_scheduler.py`](kernel_scheduler.py) | 把选择器收成最多 6 行。超出时给出提示 |
| [`../linope.json`](../linope.json) | 启动声明。命令是 `python -m capability.program capability/agent_loop/seat_plugin.py` |

进程、资源和命令在 [`kernel/`](../../../kernel/README.cn.md)。
