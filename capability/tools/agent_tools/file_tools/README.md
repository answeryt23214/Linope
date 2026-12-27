# file_tools

English | [中文](README.cn.md)

Managed calls use the LP's `workspace` handle. `tools.write` requests `write`. `tools.edit` requests `read` and `write`, reads the source, and submits a write only after a successful match. The kernel authorizes each operation separately. There is no local path fallback or atomic version check.

File tools for one capability process. `load` accepts kind `tool` and a mapping. Paths are resolved by the filesystem backend the plugin calls. The room's write mode is [`kernel/environment`](../../../../kernel/environment/README.md).

| Plugin | Schema name | Role |
|---|---|---|
| `read_plugin.ts` | `read` | UTF-8 text with line numbers. `offset` defaults to 1. `limit` defaults to 2000. |
| `write_plugin.ts` | `write` | Create or replace a whole UTF-8 file. Requires `file_path` and `content`. |
| `edit_plugin.ts` | `edit`, `apply_patch` | Literal replacement or a single-file add or update with context hunks. Independent files can share a turn. |
| `str_replace_editor_plugin.ts` | `str_replace_editor` | View, create, unique literal replace, and line insert. |
| `find_plugin.ts` | `find` | List immediate entries or pass a glob `pattern` to search recursively. |
| `grep_plugin.ts` | `grep` | File contents matched by a regular expression. |
| `read_image_plugin.ts` | `read_image` | PNG, JPEG, WebP, or GIF images for the desktop and vision models. |
| `file_plugin.ts` | `read_file`, `write_file`, `patch`, `search_files` | Combined module. `PLUGIN_NAME` is `file_ops`. |

## DeepSeek Harness tools

Each single-purpose plugin imports its DeepSeek Harness 0.3.0-rc.4 package on demand. The [Cordis bridge](../harness.ts) creates a DSH `ToolsService` and `NativeToolRegistry` per request. `ctx.tools.execute()` runs pre/post hooks, validates results and renders output in the plugin process without starting the DSH CLI. Linope retains workspace grants, write locks and process scheduling.

`@deepseek-ai/dsh-tool-fs` supplies `read`, `write`, `read_image`, `edit` and `apply_patch`. `@deepseek-ai/dsh-tool-str-replace-editor` supplies `str_replace_editor`. `@deepseek-ai/dsh-tool-fs-search` supplies `grep` and pattern matching for `find`.

- `find` lists immediate entries directly through the workspace `list` grant. Pattern searches use `list` and `stat` to stage empty files with authorized names and modification times. DSH `glob` returns up to 100 paths, newest first. Both modes leave content unread.
- DSH validates and normalizes images. The desktop displays the returned bytes and the provider adapter sends images as visual input to a vision-capable model.

- `read` keeps Linope line numbers. The default window contains up to 2,000 lines or 50 KiB of line text, with 2,000 characters per line. An explicit `limit` can request up to 10,000 lines. Continue with `next_offset`. The kernel forwards the full tool output for the current call.
- `grep` copies authorized files into a temporary directory, runs DSH's ripgrep and removes the copies. It shows up to 250 matching lines. Specify `path` to reduce copying. The `include` filter applies during search.
- The operations on `tools.edit` share file locks. DSH edits a private copy. The adapter rechecks the original and publishes through the authorized handle. Each `apply_patch` accepts a single Add File or Update File matching `file_path`. Calls on different files are authorized independently, with no cross-file rollback.

## Model Experience

### Tool schema

#### What the model sees

`tool_schemas()` on each plugin. Usage text for `tools.read`, `tools.write`, `tools.edit`, `tools.find`, and `tools.grep` lives in the sibling `*.prompt.md` files.

#### Token effect

One fixed schema per visible tool, plus the returned text. `read` caps a call at `limit` lines, default 2000.

#### KV Cache effect

The schema is prefix-stable while the plugin and its visibility are unchanged. A tool result appends after that prefix.

## Known Limitations and Deferred Work

- **`read` and `read_file` require UTF-8 text** — DSH checks the authorized bytes rather than inferring file contents from the extension. Use `read_image` for images.
- **`file_ops` reuses DSH in one plugin process** — `read_file` and `write_file` use `read` and `write`. The `replace` and `patch` modes of `patch` use `edit` and `apply_patch`. Both require an explicit `path`; a patch can only add or update that file. `search_files` uses `grep` for content (ripgrep regex) and `glob` for names (newest first). Linope handles per-request grants, locks, pagination, redaction and caching. There is no local search or replacement fallback.
