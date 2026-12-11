# Linope

Linope contains a Rust kernel, standalone terminal/desktop interfaces, and an independent Node.js 24 capability package.

The three parts are deliberately disconnected in this migration. The UI shows “未连接” and keeps local editing, help, window management and file opening. Capability-dependent commands return `CapabilityNotConnected` until a host is explicitly implemented in a later change.

## Build and test

```sh
npm ci
npm ci --prefix capability
npm ci --prefix ui
npm test --prefix capability
cargo test --manifest-path kernel/Cargo.toml --locked
npm run build --prefix ui
npm run tui
```

Use `npm run desktop` to open the standalone Electron interface. Node.js 24 is required. The capability package builds and tests without a Python executable. Native dependency installation may require platform build tools when a prebuilt binary is unavailable.

The Rust resource pool, leases, memory, scheduler, model-driver abstraction, ledgers and error types remain. No model or tool is started by the UI or kernel.

See [capability API](capability/README.md), [migration file map](docs/capability-ts-migration-map.json), [implementation notes](docs/capability-typescript-migration.md) and [platform validation](status.md). The technical reports describe the original architecture; they are not instructions for connecting the current modules.
