# linope/ — the conversation process

English | [中文](README.cn.md)

This process holds one memory and one tool list. The turn does not run here. The old loop that turned by itself is gone.

A user sentence lands on this process's task. The program counter says whether the next step asks the model or runs a tool. The final result of the step that just finished is the `result` register. No command ends the turn and is written as `model`. One command from the page sets the counter to `wait_tool`; when it finishes, the result is written as `tool` and the counter returns to `ask_model`.

Scheduling is [`kernel/scheduler/llm_scheduler`](../../../kernel/scheduler/llm_scheduler/README.md). The commands on the page are [`kernel/communication/page.py`](../../../kernel/communication/page.py). A configured tool with no schema stays off the page.

| File | Role |
|---|---|
| [`../seat_plugin.py`](../seat_plugin.py) | The conversation process entry. It accepts `load` and does not choose the next step |
| [`../kernel_scheduler_plugin.py`](../kernel_scheduler_plugin.py) | The tool process. `process start agent_loop.kernel_scheduler` starts it. `load tool` hands it an address, and it returns the shortened selector and any notice. It does not call `show` inside the process |
| [`kernel_scheduler.py`](kernel_scheduler.py) | Shortens a selector to at most six rows and names the rows left out |
| [`../linope.json`](../linope.json) | The start declaration. The command is `python -m capability.program capability/agent_loop/seat_plugin.py` |

Processes, resources, and commands are [`kernel/`](../../../kernel/README.md).
