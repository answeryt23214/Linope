# context_scheduler — the conversation process

English | [中文](README.cn.md)

This process holds one memory. A `with model` load here chooses the prompts and the question, then asks with `model run`. `turn` only queues that call and lends a core.

Command offers still live in [`kernel/communication/page.rs`](../../kernel/communication/page.rs). This turn does not assemble that page.

| File | Role |
|---|---|
| [`seat_plugin.py`](seat_plugin.py) | The conversation process entry. It accepts `load` and does not choose the next step |
| [`kernel_scheduler_plugin.py`](kernel_scheduler_plugin.py) | The tool process. `process start context_scheduler.kernel_scheduler` starts it. `load tool` hands it an address, and it returns the shortened selector and any notice. It does not call `show` inside the process |
| [`kernel_scheduler.py`](kernel_scheduler.py) | Shortens a selector to at most six rows and names the rows left out |
| [`linope.json`](linope.json) | The start declaration. The command is `python -m capability.program capability/context_scheduler/seat_plugin.py` |

Processes, resources, and commands are [`kernel/`](../../kernel/README.md).
