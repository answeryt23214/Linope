# 旧连接层删除与 TypeScript 迁移

本轮交付的状态是 **Rust 内核、TUI/桌面和能力模块彼此断开**。能力可作为独立 Node.js 24 包使用；本轮没有重建适配器、stdio RPC、握手或前端连接协议。

## 内核文件

| 文件 | 最终处理 |
|---|---|
| `kernel/command/actions.rs`、`server.rs` | 删除旧前端动作层和 JSONL 服务入口。 |
| `kernel/command/mod.rs`、`dispatch.rs`、`main.rs`、`Cargo.toml` | 清除旧服务声明、会话启动分支和 test-peer 构建入口，保留独立 CLI。 |
| `kernel/command/runtime.rs`、`model.rs` | 删除反向命令、连接身份、请求流转和插件 load/ping 封装；无外部实现时返回 `CapabilityNotConnected`。 |
| `kernel/scheduler/model_core/provider.rs` | 删除 Python 模型桥。 |
| `kernel/scheduler/model_core/model.rs`、`mod.rs` | 保留通用 `ModelDriver`/卡片抽象与核心调度，默认使用明确报错的断开驱动。 |
| `kernel/process/process_runtime/{runtime,adapter,mod}.rs` | 删除启动握手、管道读取和旧插件协议。 |
| `kernel/process/process_creat/{instances,activation}.rs` | 删除 Python 启动表发现和序列化连接载荷；声明保留为独立数据。 |
| `kernel/process/process_manager/capability_process.rs` | 仅保留已有原生子进程的生命周期所有权和清理。 |
| `kernel/process/reconcile.rs` | 保留独立资源挂接、租约和账本回滚；重复挂接失败不会释放已有记录。 |
| `kernel/environment/{confine,sandbox_vocab}.rs` | 删除 Python 沙盒桥；需要外部沙盒时明确报告未连接。 |
| `kernel/process/tests/ipc_peer.rs`、`kernel/tests/actions.rs`、`kernel/command/tests/test_session.rs` | 退役旧握手/管道/前端协议测试；机制测试保留，新增离线 CLI 与资源回滚测试。 |

资源池、调度、记忆、账本、错误类型和内部结果事件仍由 Rust 持有。内部 `EventSink` 和调度关联字段属于机制，不再绑定任何前端传输。

## 前端文件

删除 `tui/link/session.ts`、`protocol.ts`、`tui/kernel.js`/声明，以及 Electron `kernel-session.cjs`、`secure-environment.cjs` 和 React `useKernelSession.ts`/协议文件。调整 `tui/main.ts`、`bin.js`、`state.ts`、`screen.ts`、`linope.cmd`、Electron 主/预加载文件、桌面状态、对话、设置和附件引用。

桌面使用 `useDesktopState.ts`，输入区显示“未连接 · 可编辑草稿”，发送/新建对话/应用模型配置禁用。保留本地草稿、帮助、窗口、设置和文件打开。TSX 能力界面继续构建；扫描排除 `dist`、`build`，避免复制目录重复注册应用。

## 能力业务

[逐文件清单](capability-ts-migration-map.json) 登记 163 个原 Python 文件的 SHA-256、替代模块/删除类别以及测试去向。测试按业务分组合并，清单是可追溯关系，不是覆盖率百分比。旧进程/CLI 断言由离线边界检查替代。

- 四种模型接口使用 HTTP/SSE，保留多模态、思考、工具调用、usage、容量规则和请求恢复；JSON 卡片保留。
- 文件工具显式接受权限依赖，保留路径检查、编辑冲突、分页、去重、过期提醒、搜索和图片结果；原独立 V4A 后端仍明确不可用。
- Shell 使用显式命令依赖；PTY 每个调用方独立持有 worker、输出、会话和退出清理。该 worker 仅封装终端原生句柄，不是内核或前端适配层。
- Windows ACL/restricted-token 使用 Koffi；保留 DeepSeek Harness MIT 许可。写限制仍标记 partial；读取/网络、Everyone ACE 和硬链接边界不变。
- Docker 改用 CLI，默认 `node:24-slim`；MCP 使用官方 Streamable HTTP TS 客户端。本地替身覆盖协议和容器生命周期。
- 压缩/裁剪函数保留静态导出，模型、记忆、估计器和策略显式注入；调度不再拼接 Rust 命令、读取 PID 或全局会话。
- `run_code` 使用 TS/JS、TypeScript 转译和 Pi Codemode，覆盖工具调用、输出、返回、超时和取消。现有 Pi JavaScript 会话库与 TSX 界面保留，旧管道入口删除。

## 复现检查

```sh
node scripts/check-offline.mjs
npm test --prefix capability
cargo fmt --manifest-path kernel/Cargo.toml --check
cargo clippy --manifest-path kernel/Cargo.toml --locked --all-targets -- -D warnings
cargo test --manifest-path kernel/Cargo.toml --locked
node ui/node_modules/typescript/bin/tsc -p ui/tsconfig.json --noEmit
npm run build --prefix ui
```

能力测试不调用付费模型。空 PATH 的子进程测试验证文件/TS 代码执行不发现 Python。Windows 已进行实际 ACL、受限进程和终端测试；Linux/macOS 的原生执行及真实 Docker 服务需在对应环境另行验证。

## 本机验收记录（2026-12-11）

- Node.js 24.12.0；能力模块 strict 类型检查、独立构建和 77 项测试全部通过，无跳过。Windows ACL、受限进程、PTY 和本地 OAuth 回调在本机权限环境完成验证；受限执行环境会阻止其中部分系统操作。
- Rust 格式检查、Clippy（所有目标、警告视为错误）通过；49 项单元测试与 2 项离线 CLI 测试通过。为避免覆盖正在使用的旧程序，验证使用隔离的 Cargo 输出目录。
- 桌面 TypeScript 检查与生产构建通过，TUI 编辑、渲染及桌面消息路由检查通过。
- 最终能力包在独立目录仅安装生产依赖后，使用空 PATH 执行文件读写、TS 代码和模型卡片发现。包内未包含 Python 源码/字节码、环境文件或旧连接入口。
- 能力构建会先清空自身 `dist`，避免旧启动表或已删除模块残留；离线检查同时核对源码和构建目录中的旧连接文件。
- 产物为 `dist/linope-capability-0.1.2.tgz` 和 `dist/linope-kernel.exe`。Docker 生命周期、MCP 和模型流使用本地替身测试；未调用付费模型 API，未实测真实 Docker 服务或 Linux/macOS 原生后端。
