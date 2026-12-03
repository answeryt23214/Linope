# turn

English | [中文](README.cn.md)

When several turns want the model at once, this directory decides who asks
first. A turn that receives a core asks once, with the sentence itself. When
that call ends, the reply is stored on the task, the core is free, and the
next sentence stands in line again.

A model call that has started runs to the end. The scheduler does not read
the reply, run a tool from it, or ask again.

Model cards and model cores live in
[`model_core`](../model_core/README.md). `model use` installs a
card. `model run` asks the model. Tools are capability processes. Each lap of
the kernel, [`clerk`](../../command/process/clerk.py) calls `Drive.step`
here.

## Scripts

| Script | Role |
|---|---|
| `__init__.py` | The old import. `from kernel.scheduler.turn import Book` returns `model_core.book.Book`. |
| `book.py` | The three lines: ready, using, and waiting. `tests/test_book.py` tests this file. |
| `drive.py` | Moves an open turn forward. It collects the model reply, gives a free core to the front of the line, and asks once on a thread. |
| `tests/test_book.py` | Line order. One core goes to one task; a wait frees the core; a finished wait stands at the back; the first free core takes the front task. |
| `tests/test_lend.py` | One sentence asks once. A second sentence waits until that model call ends. Two cores run together, and the next sentence takes the first core that frees. |

## book.py

`Book` keys a task by id. A process leader uses its pid. A later sentence of
the same process is `pid.tN`.

A task stands on one line at a time.

| Line | Meaning |
|---|---|
| ready | It can ask the model, and it is waiting in line |
| using | It is asking now. The state string is `using_model`, and it holds one core |
| waiting | It left to read a file, run a command, or wait on a tool |

| Entry | What it does |
|---|---|
| `admit` | Puts the task at the back of ready. If it was already on another line, it is taken off that line first. |
| `grant` | Gives a free core to the front task, or to a named task that is still in ready. Returns nothing when that core is taken or the line is empty. |
| `begin_wait` | The task left to wait. The core it held is free. |
| `finish_wait` | The wait is over. The task stands at the back of ready. |
| `finish` | The task is done and leaves every line. |

`state` says where the task is. A task that was never admitted has an empty
string. `ready_keys` is the ready order. `using_cores` is the cores currently
held. `core_for` is the core this task holds. `model_busy` is true when at
least one core is in use.

Before a task is given a core, it only stands in ready. The first core that
frees takes whoever is at the front then.

`drive.py` uses `model_core.book.Book` for ready and using. It does not
call `begin_wait` or `finish_wait`.

## drive.py

`Turn` is one turn: one sentence a process is handling. It keeps that
sentence, the step it is on, the core it holds, and whether a background
thread is still running.

`load tool ... with model` sets the program counter to `ask_model`. The conversation process builds the body. The reply text is written into `result`, and the counter becomes `done`. An error is written into `result` the same way.

| Step | Meaning |
|---|---|
| `want` | Ready to ask the model, waiting for a core |
| `using` | Asking the model now |

| Entry | What it does |
|---|---|
| `admit_load` | A `load` arrived. Opens one turn on that process |
| `admit_ask` | One process asks another that names a model. Both record who they are talking to, and a turn opens on the process that was asked. A receiver with no model is not opened |
| `step` | Moves the open turns forward one step |
| `busy` | True while any turn is still open |

`step` takes a finished model call out of the mailbox and ends that turn,
then gives a free core to the front turn whose step is `want`. When the set
of busy cores changes, it emits `model.slot`.

A model call runs on a thread, on the `model.run` of the core it was given.
The body is the sentence. A sentence that starts with `{` or `[` and is valid
JSON is passed as JSON. The model card is not loaded here.

While the call is running, the process is noted `self`. A process that is
still alive, with no other turn open on that process, is noted `sleeping`
when the call ends.

`is_model_process` always returns false.

A sentence that arrives while the leader turn is still open becomes another
task here, id `pid.tN`. Whether that sentence is accepted is decided first in
[`listen.py`](../../command/process/listen.py), which checks that the process
can hold another turn at the same time.
