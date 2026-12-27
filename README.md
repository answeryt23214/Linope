# Linope

Linope connects a resident Rust workspace kernel, terminal and Electron interfaces, and Node.js 24 capability processes over authenticated local JSON-RPC connections (protocol 2). Both interfaces share the same kernel.

The conversation process owns live context in memory. To read a range from a versioned link, the model calls `process_show` and the kernel executes `process show`. Closing the conversation releases its tool results. Records, the search index and Git are written asynchronously. Archive failures are reported as `archive.failed` and may leave gaps.

The host uses loopback TCP and a persistent workspace secret in `.linope/access.key`. Keep this file private. Plugins receive a single-use credential over standard input. Sessions, requests and replies stay off disk during delivery.

The context scheduler returns an ordered list of messages within the authorized scope. Use `with model` for kernel-managed inference and tool calls. The kernel handles resource scheduling and command execution.

## Build and run

```sh
npm ci
npm ci --prefix capability
npm ci --prefix ui
npm run build:capability
cargo build --release --manifest-path kernel/Cargo.toml --locked
npm run build --prefix ui
node tui/bin.js
```

Each plugin is delivered as one `.lp` file in `plugins/`. The versioned original lives beside the plugin source, and the kernel scans the trusted install directory at startup, indexes the packages, and starts a plugin only when a caller asks. Adding or removing a plugin does not require editing the kernel or a central registry. If a declared shared runtime is missing, only the affected plugins are marked unavailable.

After a global link, use `linope` or `linope desktop`. Launch from your workspace or pass `--workspace <directory>`. The kernel starts automatically and remains running when an interface closes.

Start a context query process in the terminal. No model configuration is required.

```text
process start context_scheduler.linope_scheduler
process list
load tool <PID> -- {"question":"List this directory","extra_prompt":"Names only"}
```

A query returns context with optional tool details. It does not run commands or call a model. Use `forever` or `for` to load prompt files. After configuring a model with `model use model.openai_chat_model`, run `load tool <PID> with model -- List this directory`. The kernel sends authorized schemas in `tools`, executes native calls with explicit PIDs and records the final answer once when memory append is authorized. `model run` returns a single inference without executing tools.

Replace `<PID>` with the returned logical process ID. The same commands can be submitted from a shell using the `linope` prefix.

The bundled OpenAI-compatible card defaults to DeepSeek. Configure your own endpoint and model with `--change base_url=<url> --change model=<name>`. Credentials are resolved through authorized kernel resources.

Use `/cancel` to cancel a request and `/answer <question-id> <answer>` for questions. Desktop conversations bind to selected processes.

### Timeouts and retries for long tasks

The kernel imposes no overall execution timeout on `load`, `ask` or `model run`. Requests can wait for scheduling, inference and tool execution. Users can cancel requests, clients can set explicit timeouts and tools retain their own limits.

Each model call retains its 300-second budget. For transient network errors before the first response frame, the provider waits 0.5, 1 and 2 seconds between attempts. Network retries and parameter corrections share a limit of four attempts. Cancellation, authentication failures and partially received streams are never retried.

## Verification

`npm run check` runs Rust checks, capability tests, connection integration, real terminal input, local model/tool round trips and an Electron renderer connection check. Local tests need no paid model key.

If a plugin fails to start, check that its `.lp` file is in the install `plugins/` directory, that the package is intact, and that the declared shared runtime is available. Tool details appear only after the caller starts the tool and names it in `disclosed`.

Use `linope kernel status`, `stop` and `start` to manage the workspace service. The launcher chooses the most recently built debug, release or packaged executable. Restart an existing kernel after its tasks finish to load a newer build.

See [scheduler API](capability/context_scheduler/linope_scheduler.md), [capability API](capability/README.md) and [Chinese instructions](README.zh.md). Runtime validation has been performed on Windows.

## 运行日志

`log runtime` 和桌面「设置 → 运行日志」共用 `context.search` 的诊断视图。查询按请求合并计时、调用关系和诊断事件，不把结果写回业务归档。诊断分卷位于 `.linope/file_system/diagnostics/<kernel_epoch>/`，只轮转、不自动删除。旧的 `log`、`log <pid>` 和 `trace <pid>` 保持原语义。
