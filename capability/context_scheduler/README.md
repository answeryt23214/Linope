# Conversation scheduling

`seat_plugin.ts` composes system/history/question messages and runs a bounded model/tool loop using explicit `context.memory`, `context.model` and `context.tools`. It does not assemble Rust commands or read a PID/global session.

`kernel_scheduler.ts` keeps selector shortening to six rows and identifies omitted ranges. `read_selector` invokes only the injected memory reader. `compose.ts` retains message ordering. `desktop.tsx` remains an offline interface. See [capability API](../README.md).
