# Processes and prompt files

English | [中文](README.cn.md)

`process start <capability>` launches the declared command and waits for authentication and readiness. Use `--count` for multiple instances, `--change topic=value` for settings, `--max-runtime-seconds` for a deadline and `--once` to close after a business call. Configure model providers with `model use`.

Use `process list` to find the logical PID. These examples assume PID 6.

```text
process list
load tool 6 forever -- 1 identity.md
load tool 6 fe -- 2 rules.md
load tool 6 for 30m -- 3 temporary.txt
load tool 6 with model -- Hello
process show 6
load tool 6 forever -- replacement.json !
process stop 6
```

`load tool <pid> -- <body>` sends a request. The default and `no model` return the process output. `with model` forwards it to the configured model and accepts an optional history selector. The model selects a PID from `process_list` or a startup result. The kernel removes `pid` and `with_model` before delivery. A mixed batch pairs private results with placeholders by call ID. A fully private batch ends without further inference. `ask <pid> -- <task>` requires exactly one other live business process as sender. `ping <pid>` checks readiness. `list`, `show` and `trace` accept an optional `process` prefix.

## File lifetime

- `forever` and `fe` last for the current instance. `for` takes a positive integer with a time unit, such as `30s`, `30m`, `2h`, `3d` or `1w`. The aliases `sec`, `min` and full singular and plural names also work.
- An administrator can import sandbox-readable workspace `.md`, `.txt` and `.json` files. The target needs read and append access to private system memory. Protected paths, credentials and links are rejected.
- Imports capture file contents at load time. New files append by default. Positions start at 1. Reloading a path updates its content and lifetime. A trailing ` !` replaces dynamic files while retaining the default prompt and history.
- Imports return metadata and create no user message or inference. The default prompt precedes dynamic files, history and current input. The first read, inspection or turn after expiry removes the file and emits one `memory.expired` event. In-flight inference retains its context.
