> Current migration: no frontend or capability transport is attached. External-capability commands report CapabilityNotConnected. Resource/memory/scheduler mechanisms remain. See [migration notes](../../../docs/capability-typescript-migration.md).

# model_core

[English](README.md) | 中文

这里调度模型这一类 CPU 式计算资源，不调度模型进程。`Book` 维护
一条共享的 ready、using、waiting task 队列；同时最多有配置数量的
task 可以执行 `model run`，每条占一个模型核。还没有拿到核的 task
不预先绑定核，哪个核先空出来就把 ready 队头给哪个核。

读文件、搜索、跑命令、启动工具都是等待。task 进入等待后，模型让给
队头的另一条 task；等待结束的 task 回到共享 ready 队尾。队头可以是
另一个进程，也可以是同一个进程里后到的一句话（`pid.tN`）。那一条
带着自己的寄存器和自己那一轮的消息。模型调用已经开始后，必须让它
完成。连续的 `model run` 仍留在原核，直到进入等待或回合结束。

模型核数量由 `model cores <数量>` 设置，默认是一核。模型卡片由
`model use` 安装到每一个核，真正执行由 `model.rs` 调用
`capability.model.model_runtime`。模型没有 pid，也不进入进程资源账本。

book.py：三条队。ready 是等着问，using 是正在问、占着一颗核，waiting 是离开去干别的、核已经让出来。哪颗核先空，就给当时的队头。
cores.py：核的池子。默认一颗，model cores <数量> 可以增减。model use 把同一张卡片装到每一颗核上。它只负责核在不在、忙不忙，不决定下一句谁来问。
model.py：一颗核本身。拿着装好的卡片，读密钥，然后调用 capability.model.model_runtime 把这一次问发出去。一颗核同时只跑一次。
