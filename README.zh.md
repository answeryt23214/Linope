# Linope

项目保留 Rust 内核、TUI/桌面界面和能力业务。当前三者保持断开；界面显示“未连接”，后端操作禁用，草稿编辑、帮助、窗口管理和文件打开继续可用。

能力业务已迁至独立的 Node.js 24 TypeScript 包。接口为异步 `load(kind, body, callParams, context)`；依赖由调用方显式传入，本轮没有替代旧适配层的新 RPC 或前端协议。

## 构建与测试

```sh
npm ci
npm ci --prefix capability
npm ci --prefix ui
npm test --prefix capability
cargo test --manifest-path kernel/Cargo.toml --locked
npm run build --prefix ui
npm run tui
```

桌面入口是 `npm run desktop`。能力运行不依赖 Python。原生依赖没有适用的预编译包时，需要本机编译工具。

内核的资源池、租约、记忆、调度、模型驱动抽象、账本和错误类型保留。外部能力相关入口明确返回 `CapabilityNotConnected`。

详见[能力接口](capability/README.cn.md)、[逐文件清单](docs/capability-ts-migration-map.json)、[实施说明](docs/capability-typescript-migration.md)及[平台验证](现状.md)。技术报告描述历史架构，不代表本轮已经重新接线。
