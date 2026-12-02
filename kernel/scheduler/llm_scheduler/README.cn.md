# llm_scheduler

[English](README.md) | 中文

好几轮同时要问模型时，谁先问、谁先让开，在这里排。一轮转去读文件或跑工具，占着的核就空出来，排在前面的另一轮可以先问。等完的那一轮回到队尾。

已经开始的提问会跑完。刚问完，下一行还是 `model run`，就留在原来的核上。

模型卡片和模型核在 [`model_scheduler`](../model_scheduler/README.cn.md)。`model use` 装卡片，`model run` 去问。工具是 capability 进程。内核转一圈，[`clerk`](../../command/process/clerk.py) 调一次这里的 `Drive.step`。[`model_scheduler/drive.py`](../model_scheduler/drive.py) 从这里导入 `Drive`、`Turn`、`is_model_line`、`is_model_process`。

## 脚本

| 脚本 | 作用 |
|---|---|
| `__init__.py` | 旧入口。`from kernel.scheduler.llm_scheduler import Book` 得到 `model_scheduler.book.Book`。 |
| `book.py` | 三条队：ready、using、waiting。`tests/test_book.py` 测的是这个文件。 |
| `drive.py` | 把打开的一轮往下推。收后台结果，读进程的下一行，把空核交给队头。问模型和跑命令都在线程里。 |
| `tests/test_book.py` | 队的顺序。一个核一次给一条任务；去等时核让出来；等完排回队尾；哪个核先空就给队头。 |
| `tests/test_lend.py` | 用假进程走完一轮。问模型、读文件或跑工具、把核让给别的进程或同一进程的后一句，再接着问。帮手完成时，一次只送回最早的那条。 |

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

`drive.py` 用的是 `model_scheduler.book.Book`。进出队的规则和这个文件一样。

## drive.py

`Turn` 是一轮：一个进程正在处理的一句话。上面记着这句话、停在哪一步、占了哪一核、后台线程还在不在，以及开出去的帮手。

`load message` 把程序计数器设成 `ask_model`。system 来自记忆里的 system 行。页上是这一问已经点名的行，并带上还剩多少。调度器把这一步的最终结果写入 `result`。没有命令就结束，并写成 `model`。页上的命令各开一条线程，计数器改成 `wait_tool`，核让出来。一条线程结束就写入它的 `result`，并按完成顺序追加一行 `tool`。这一批都写完，计数器回到 `ask_model`。有一行不在页上，整段写成 `rejected`，留在原核上再问一次。

| 步骤 | 意思 |
|---|---|
| `want` | 要问模型，在 ready 里等核 |
| `using` | 正在问模型 |
| `wait` | 工具线程还在跑。核已经让出来 |

| 入口 | 做什么 |
|---|---|
| `admit_load` | 一条 `load` 进来，给这个进程开一轮 |
| `admit_ask` | 一个进程问另一个。两边记下在跟谁说话，在被问的进程上开一轮 |
| `step` | 往前推一步 |
| `busy` | 还有没结束的轮 |
| `run_command` | 跑一行命令。平时交给 `execute_line` |

`step` 先把后台线程放进邮箱的结果取出来，交给对应的一轮，再把空核给正处在 `want` 的队头。占着的核变了，发出 `model.slot`。

问模型在线程里跑，调的是分到的那一核上的 `model.run`。正文以 `{` 或 `[` 开头、并且是合法 JSON 时，按 JSON 交进去。

一轮开头发出 `turn.started`，结束发出 `turn.completed`。进程还活着、这个进程上没有别的轮，就记成 sleeping。出错时 `turn.completed` 里带上错误。

`is_model_process` 固定返回假。

组长这一轮还开着时，后到的一句话在这里另开一条 task，id 是 `pid.tN`。这一句能不能送进来，由 [`listen.py`](../../command/process/listen.py) 先看这个进程能不能同时多开一轮。
