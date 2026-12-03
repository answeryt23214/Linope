# turn

[English](README.md) | 中文

好几轮同时要问模型时，谁先问，在这里排。领到核的一轮用这句话问一次。问完，回复写在这条 task 的 `result` 上，核空出来，下一句再排队。

已经开始的提问会跑完。调度器不读回复，不按回复跑工具，也不再问一次。

模型卡片和模型核在 [`model_core`](../model_core/README.cn.md)。`model use` 装卡片，`model run` 去问。工具是 capability 进程。内核转一圈，[`clerk`](../../command/process/clerk.py) 调一次这里的 `Drive.step`。

## 脚本

| 脚本 | 作用 |
|---|---|
| `__init__.py` | 旧入口。`from kernel.scheduler.turn import Book` 得到 `model_core.book.Book`。 |
| `book.py` | 三条队：ready、using、waiting。`tests/test_book.py` 测的是这个文件。 |
| `drive.py` | 把打开的一轮往下推。收模型回复，把空核交给队头，在线程里问一次。 |
| `tests/test_book.py` | 队的顺序。一个核一次给一条任务；去等时核让出来；等完排回队尾；哪个核先空就给队头。 |
| `tests/test_lend.py` | 一句问一次。第二句等这次模型调用结束。两核同时问，下一句拿走先空出来的那一核。 |

## book.py

`Book` 用任务 id 当钥匙。进程组长是它的 pid，同一进程后到的一句是 `pid.tN`。

一条任务同时只站在一条队上。

| 队 | 意思 |
|---|---|
| ready | 可以问模型，排着队 |
| using | 正在问。状态写成 `using_model`，占着一个核 |
| waiting | 离开了，去读文件、跑命令或等工具 |

| 入口 | 做什么 |
|---|---|
| `admit` | 排到 ready 队尾。这条已经在别的队里时，先拿出来。 |
| `grant` | 把一个空核交给队头，或交给点了名、还在 ready 里的那条。核已经被占，或队是空的，就返回空。 |
| `begin_wait` | 这条去等。它占的核空出来。 |
| `finish_wait` | 等完了，排回 ready 队尾。 |
| `finish` | 做完了，从三条队里去掉。 |

`state` 看这条现在在哪，没进过队就是空字符串。`ready_keys` 是 ready 的先后。`using_cores` 是正在被占的核号。`core_for` 是这条占的是哪一核。`model_busy` 表示至少有一个核在用。

领到核之前，任务只排在 ready 里。哪个核先空，就给当时的队头。

`drive.py` 用 `model_core.book.Book` 的 ready 和 using。它不调用 `begin_wait` 和 `finish_wait`。

## drive.py

`Turn` 是一轮：一个进程正在处理的一句话。上面记着这句话、停在哪一步、占了哪一核、后台线程还在不在。

`load tool ... with model` 把程序计数器设成 `ask_model`。交给模型的正文由对话进程装好。回复原文写入 `result`，计数器变成 `done`。出错时同样把错误写入 `result`。

| 步骤 | 意思 |
|---|---|
| `want` | 要问模型，在 ready 里等核 |
| `using` | 正在问模型 |

| 入口 | 做什么 |
|---|---|
| `admit_load` | 一条 `load` 进来，给这个进程开一轮 |
| `admit_ask` | 一个进程问另一个点了名模型的进程。两边记下在跟谁说话，在被问的进程上开一轮。对方没有模型时，不开这一轮 |
| `step` | 往前推一步 |
| `busy` | 还有没结束的轮 |

`step` 先把问完的模型调用从邮箱取出来，结束那一轮，再把空核给正处在 `want` 的队头。占着的核变了，发出 `model.slot`。

问模型在线程里跑，调的是分到的那一核上的 `model.run`。正文是这句话本身。以 `{` 或 `[` 开头、并且是合法 JSON 时，按 JSON 交进去。这里不装模型卡片。

调用还在跑时，进程记成 `self`。调用结束、这个进程上没有别的轮、进程还活着，就记成 `sleeping`。

`is_model_process` 固定返回假。

组长这一轮还开着时，后到的一句话在这里另开一条 task，id 是 `pid.tN`。这一句能不能送进来，由 [`listen.py`](../../command/process/listen.py) 先看这个进程能不能同时多开一轮。
