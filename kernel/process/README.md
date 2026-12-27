# process/ — one pid, one resource record

English | [中文](README.cn.md)

`pid.rs` allocates logical PIDs for the workspace. PID 0 belongs to the kernel. Business processes and internal providers, tools and sandbox services share one increasing sequence starting at 1. Failed starts may leave gaps. A restart begins at 1 with a new epoch in every instance ID, keeping private grants and messages separate. Child handles and OS PIDs manage host processes.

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

The kernel reserves the logical PID, instance ID, grants and bootstrap credential before spawning the host child. Authentication and readiness precede business commands.

`compile_declaration` in `kernel/resource` hashes kind and identity into the entity key. Call parameters stay in `call_params` and do not become another entity. A kind stays exclusive until this launch names it in `shared`. Closing the record returns every lease on it. The pool unloads an entity when no record still occupies it.
