> Current migration: no frontend or capability transport is attached. External-capability commands report CapabilityNotConnected. Resource/memory/scheduler mechanisms remain. See [migration notes](../../docs/capability-typescript-migration.md).

# process/ — one pid, one resource record

English | [中文](README.cn.md)

Capability processes are peers. There is no process tree: a process and the processes it started are not stopped as one group. One operating-system `pid` has one resource record. The process is the thread-group leader task; sibling threads share its resources, and a service is not a resource owner. Each task's program counter and registers live on the task, not in this ledger.

The operating system still records the creator at creation. This directory does not inherit pipes, place the process in a job object or a process group, or signal the process from that relationship. A new process still receives the environment variables from creation, so it can start on Windows. Isolation is the handles on this record.

One non-model capability process loads one plugin. The model is managed by
`kernel/scheduler/model_core`; it has no pid or process record.

| Directory | Role |
|---|---|
| [`process_creat/`](process_creat/README.md) | Resolve the capability name and pack one `ProcessActivation` |
| [`process_runtime/`](process_runtime/README.md) | Native adapter/protocol contract; plugin loading remains capability-owned |
| [`process_manager/`](process_manager/README.md) | Lifetime of one `CapabilityProcess` |

## Contract

Files in this directory own the record. The start command is [`kernel/command/process`](../command/process/README.md). The four resource kinds are [`kernel/resource`](../resource/README.md).

| File | Role |
|---|---|
| `profile.rs` | Reads data declarations and allowed changes from the capability table, without importing plugins or model cards. |
| `declaration.rs` | `ProcessDeclaration` is the creation input for non-model processes: a capability, resource claims, and `settings`. Model provider, model id, and temperature are model-scheduler card state. `append_chosen` adds a kind the profile did not claim; a kind already present stays as the profile wrote it. `stamp_memory_space` copies `--change space=` onto the memory claim. |
| `reconcile.rs` | `start` resolves external sandbox policy, creates the OS child, compiles/binds resources and sends activation. Failure stops the child, releases leases and discards its record. |
| `resource_record.rs` | One in-memory account per pid. Status is `opening`, `ready`, `closing`, or `closed`. |
| `ledger.rs` | One file copy of those accounts, default `.linope/processes.json`. Call results and file bodies stay out of the file. |

## Which tools a model may use

A folder under [`capability/tools`](../../capability/tools/README.md) only places the file. Which commands a page offers is decided by [`kernel/communication/page.rs`](../communication/page.rs) from the tools named in the process settings. The kernel does not mark a tool read-only because of its name.

Sandbox policy lives in [`capability/sandbox`](../../capability/sandbox/README.md). Capability declarations select the mode; the external gate resolves roots/scope and `reconcile.rs` passes the resulting policy in activation. [`kernel/environment`](../environment/README.md) enforces the mode on the room: a read-only room rejects file writes, and a confined mode wraps external commands.

Creation order is: take the operating-system pid, open an empty record, write leases from the claims, build the room, then mark the record ready.

`compile_declaration` in `kernel/resource` hashes kind and identity into the entity key. Call parameters stay in `call_params` and do not become another entity. A kind stays exclusive until this launch names it in `shared`. Closing the record returns every lease on it. The pool unloads an entity when no record still occupies it.
