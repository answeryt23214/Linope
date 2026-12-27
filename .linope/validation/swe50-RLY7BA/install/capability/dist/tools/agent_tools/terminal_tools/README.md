> Current contract: Node.js 24, static TypeScript exports, explicit dependencies. Kernel and UI remain disconnected. See [capability API](../../../README.md).

# terminal_tools

English | [中文](README.cn.md)

Persistent terminal sessions, plus desktop pane tools that run only when the host injects a callback.

`load` accepts kind `tool`. Session tools talk to a terminal backend. Pane tools return an error when the host did not inject the emitter or closer.

| Plugin | Role |
|---|---|
| `terminal_open_plugin.ts` | Create an owner-isolated session. Requires `type`. Optional `name` and `cwd`. |
| `terminal_send_plugin.ts` | Send text into a session. |
| `terminal_read_session_plugin.ts` | Read retained output without sending input. |
| `terminal_list_plugin.ts` | List sessions owned by the current agent. |
| `terminal_close_session_plugin.ts` | Close one session and wait until its process tree is gone. |
| `terminal_signal_plugin.ts` | Send an allowed signal to the foreground process group. |
| `terminal_plugin.ts` | Combined terminal plugin, `PLUGIN_NAME` `terminal`. |
| `terminal_read_plugin.ts` | Read the in-app pane when the host injects a callback. |
| `terminal_preview_plugin.ts` | Open a URL or file in the preview pane when the host injects an emitter. |
| `terminal_focus_plugin.ts` | Focus a desktop pane when the host injects an emitter. |
| `terminal_close_plugin.ts` | Close a background-process tab when the host injects a closer. |

Terminal tools request built-in `terminal` operations in the source LP's `resources` array. The kernel supports `open`, `send`, `read`, and `close`. The LPs for `terminal_list` and `terminal_signal` request no resources because the kernel lacks corresponding operations. Session ownership and action mapping remain with the existing runtime.

## Model Experience

### Tool schema

#### What the model sees

`tool_schemas()` on each plugin. `terminal_open` tells the model the session survives across tool calls. Pane plugins tell the model they need a host callback.

#### Token effect

A fixed schema per visible tool. Session reads return the retained output the plugin collected, not the whole lifetime of the terminal unless the plugin's own limit says so.

#### KV Cache effect

Schemas stay prefix-stable while the plugins are unchanged. Session output appends when a later call returns it.

## Known Limitations and Deferred Work

- **Pane tools need an injected host callback** — `terminal_read`, `terminal_preview`, `terminal_focus`, and `terminal_close` do not reach a desktop on their own.
- **`terminal_plugin.ts` is a second terminal surface** — it sits beside the single-purpose session plugins.
