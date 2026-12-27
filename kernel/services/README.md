# Service groups

English | [中文](README.cn.md)

`service start <pid> ...` checks that each business process is ready and appears once. `collection.rs` records the group number, logical PIDs and instance IDs in `.linope/services.json`.

`service load <id> -- <body>` uses [service.rs](../command/service.rs) to choose the ready member with the lowest PID in the current epoch. A process exit removes its binding. A restart preserves the group record on disk and clears live bindings, so a new process with the same PID cannot receive messages from the previous group.
