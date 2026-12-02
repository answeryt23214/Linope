# llm_scheduler

English | [中文](README.cn.md)

When several turns want the model at once, this directory decides who asks
first and who steps aside. A turn that goes off to read a file or run a tool
frees the core it held, and the turn at the front of the line can ask. A turn
that finishes waiting stands at the back again.

A model call that has started runs to the end. When the next line is still
`model run`, that turn stays on the same core.

Model cards and model cores live in
[`model_scheduler`](../model_scheduler/README.md). `model use` installs a
card. `model run` asks the model. Tools are capability processes. Each lap of
the kernel, [`clerk`](../../command/process/clerk.py) calls `Drive.step`
here. [`model_scheduler/drive.py`](../model_scheduler/drive.py) imports
`Drive`, `Turn`, `is_model_line`, and `is_model_process` from this directory.

## Scripts

| Script | Role |
|---|---|
| `__init__.py` | The old import. `from kernel.scheduler.llm_scheduler import Book` returns `model_scheduler.book.Book`. |
| `book.py` | The three lines: ready, using, and waiting. `tests/test_book.py` tests this file. |
| `drive.py` | Moves an open turn forward. It collects background results, reads the process's next line, and gives a free core to the front of the line. Model calls and commands run on threads. |
| `tests/test_book.py` | Line order. One core goes to one task; a wait frees the core; a finished wait stands at the back; the first free core takes the front task. |
| `tests/test_lend.py` | Walks a turn with fake processes. Ask the model, read a file or run a tool, lend the core to another process or to a later sentence of the same process, then ask again. A finished helper is delivered one at a time, earliest first. |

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

`drive.py` uses `model_scheduler.book.Book`. Joining and leaving the lines
follows the same rules as this file.

## drive.py

`Turn` is one turn: one sentence a process is handling. It keeps that
sentence, the step it is on, the core it holds, whether a background thread
is still running, and the helpers it opened.

`load message` sets the program counter to `ask_model`. The system text is the
system row already stored in memory. The page shows the rows this turn has
named, and how much room is left. The scheduler writes that step's final
result into `result`. No command ends the turn and is written as `model`.
Each command on the page opens its own thread, the counter moves to
`wait_tool`, and the core is given up. A thread writes its `result` and
appends one `tool` row when it finishes, in completion order. When that batch
has all been written, the counter returns to `ask_model`. A line that is not
on the page rejects the whole reply, and the model is asked again on the same
core.

| Step | Meaning |
|---|---|
| `want` | Ready to ask the model, waiting for a core |
| `using` | Asking the model now |
| `wait` | Tool threads are still running. The core is free |

| Entry | What it does |
|---|---|
| `admit_load` | A `load` arrived. Opens one turn on that process |
| `admit_ask` | One process asks another. Both record who they are talking to, and a turn opens on the process that was asked |
| `step` | Moves the open turns forward one step |
| `busy` | True while any turn is still open |
| `run_command` | Runs one command line. Normally that is `execute_line` |

`step` takes finished background work out of the mailbox and hands it to the
turn it belongs to, then gives a free core to the front turn whose step is
`want`. When the set of busy cores changes, it emits `model.slot`.

A model call runs on a thread, on the `model.run` of the core it was given.
A body that starts with `{` or `[` and is valid JSON is passed as JSON.

A turn emits `turn.started` when it opens and `turn.completed` when it ends.
A process that is still alive, with no other turn open on that process, is
marked sleeping. An error is carried on `turn.completed`.

`is_model_process` always returns false.

A sentence that arrives while the leader turn is still open becomes another
task here, id `pid.tN`. Whether that sentence is accepted is decided first in
[`listen.py`](../../command/process/listen.py), which checks that the process
can hold another turn at the same time.
