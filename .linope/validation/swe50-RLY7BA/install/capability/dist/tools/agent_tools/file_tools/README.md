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

The [file adapter](harness.ts) uses the [Cordis bridge](../harness.ts) to register and execute the upstream DeepSeek Harness 0.3.0-rc.4 tools pinned in `capability/package-lock.json`. `@deepseek-ai/dsh-tool-fs` supplies `read`, `write`, `read_image`, `edit` and `apply_patch`. The DSH editor supplies `str_replace_editor`. `@deepseek-ai/dsh-tool-fs-search` supplies `grep` and pattern matching for `find`.

- `find` uses DSH `listDir` with the `list` grant for immediate entries. Pattern searches use `list` and `stat` to stage empty files with authorized names and modification times. DSH `glob` returns up to 100 paths, newest first. Both modes leave content unread.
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

- **`read` is UTF-8 text** — a binary file is outside this plugin. Images go through `read_image`.
- **`file_ops` is a second file surface** — `file_plugin.ts` is a separate plugin from the single-purpose files above.
