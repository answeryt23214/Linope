# file_tools

[English](README.md) | 中文

受管调用通过 LP 的 `workspace` 句柄访问文件。`tools.write` 申请 `write`，`tools.edit` 申请 `read` 和 `write`。局部替换先读取原文，匹配成功后再请求写入。两次操作分别由内核授权，失败时不会改用本地路径。读写是两次独立操作，不保证并发版本检查。

一个能力进程的文件工具。`load` 接受种类 `tool` 和一个映射。路径由插件调用的文件系统后端解析。房间的写入模式在 [`kernel/environment`](../../../../kernel/environment/README.cn.md)。

| 插件 | Schema 名 | 职责 |
|---|---|---|
| `read_plugin.ts` | `read` | 带行号的 UTF-8 文本。`offset` 默认 1。`limit` 默认 2000。 |
| `write_plugin.ts` | `write` | 创建或整文件替换一份 UTF-8 文件。需要 `file_path` 和 `content`。 |
| `edit_plugin.ts` | `edit`、`apply_patch` | 字面替换，或用带上下文的补丁新增、修改单个文件。多个文件可同轮分别提交。 |
| `str_replace_editor_plugin.ts` | `str_replace_editor` | 查看、创建、唯一字面替换和按行插入。 |
| `find_plugin.ts` | `find` | 省略 `pattern` 列出当前层，传入 glob 模式则递归查找文件。 |
| `grep_plugin.ts` | `grep` | 用正则表达式匹配的文件内容。 |
| `read_image_plugin.ts` | `read_image` | 读取 PNG、JPEG、WebP 或 GIF，供桌面显示或模型识别。 |
| `file_plugin.ts` | `read_file`、`write_file`、`patch`、`search_files` | 合并模块。`PLUGIN_NAME` 是 `file_ops`。 |

## DeepSeek Harness 工具

各单项插件按需导入 DeepSeek Harness 0.3.0-rc.4 包。[Cordis 调用入口](../harness.ts) 为每次请求创建独立的 DSH `ToolsService` 和 `NativeToolRegistry`，由 `ctx.tools.execute()` 运行调用前后钩子、校验结果并渲染输出。工具在当前插件进程内运行，无需启动 DSH CLI。Linope 仍负责工作区授权、写锁和进程调度。

`read`、`write`、`read_image`、`edit` 和 `apply_patch` 来自 `@deepseek-ai/dsh-tool-fs`。`str_replace_editor` 使用 `@deepseek-ai/dsh-tool-str-replace-editor`。`grep` 和 `find` 的模式搜索来自 `@deepseek-ai/dsh-tool-fs-search`。

- `find` 列目录时直接使用工作区的 `list` 授权返回名称和类型。按模式查找时，使用 `list` 和 `stat` 将获准的文件名和修改时间映射到临时目录，再用 DSH 的 `glob` 返回最近修改的 100 条路径。两种模式都不读取正文。
- `read_image` 用 DSH 校验和处理图片。桌面使用返回的图片数据。模型适配器将图片作为图像输入发送，需要模型支持视觉输入。

- `read` 保留原有行号格式，默认窗口为 2,000 行、50 KiB 行文本，每行截取前 2,000 个字符。显式指定 `limit` 时最多允许 10,000 行。需要继续读取时返回 `next_offset`。内核完整返回本次工具输出。
- `grep` 将本次获准读取的文件复制到临时目录，调用 DSH 的 ripgrep，最后清理副本。模型最多看到 250 条匹配。指定 `path` 能减少复制量，`include` 在搜索阶段过滤。
- `tools.edit` 的两个操作共用文件锁。DSH 在私有副本上执行修改，适配器复核原文后通过原授权句柄写回。每次 `apply_patch` 仅处理一个与 `file_path` 一致的 Add File 或 Update File。跨文件调用独立授权，不提供跨文件回滚。

## 模型体验

### 工具 schema

#### 模型看到什么

每个插件上的 `tool_schemas()`。`tools.read`、`tools.write`、`tools.edit`、`tools.find` 和 `tools.grep` 的用法说明在旁边的 `*.prompt.md`。

#### Token 影响

每个可见工具一份固定 schema，加上返回的文本。`read` 把一次调用限制在 `limit` 行，默认 2000。

#### KV Cache 影响

插件及其可见性不变时，schema 的前缀稳定。工具结果追加在该前缀之后。

## 已知限制与暂缓事项

- **`read` 和 `read_file` 只读 UTF-8 文本** — DSH 检查已授权的文件字节，不按扩展名推断内容。图片走 `read_image`。
- **`file_ops` 在同一个插件进程内复用 DSH** — `read_file` 和 `write_file` 使用 `read` 和 `write`。`patch` 的 `replace` 和 `patch` 模式分别使用 `edit` 和 `apply_patch`，两者都要求显式 `path`，补丁仅允许新增或修改该文件。`search_files` 按内容使用 `grep`（ripgrep 正则），按文件名使用 `glob`（通配模式，最新修改优先）。Linope 负责授权、写锁、分页、脱敏和缓存；每次请求单独授权，不回退到本地搜索或替换。
