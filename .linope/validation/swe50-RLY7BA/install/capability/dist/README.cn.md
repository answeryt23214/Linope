# 独立能力模块

运行环境为 Node.js 24。 From this directory run `npm ci`, `npm run check`, `npm run build`, and `npm test`. The package owns business functions and static declarations; no kernel/frontend transport is attached.

```typescript
import {createCapability, resolve_policy, SandboxFileAccess} from '@linope/capability';
const cwd = process.cwd();
const context = {cwd, files: new SandboxFileAccess(await resolve_policy({scope:'workspace', mode:'read-only', cwd}))};
const read = createCapability('tools.read', context);
const result = await read.load('tool', {file_path:'README.md'});
```

Every module exposes async `load(kind, body, callParams, context)`. `types.ts` defines explicit file, credential, command, model, memory, tool, question and progress dependencies. Missing required dependencies fail explicitly. `createCapability(name, context)` retains per-caller state for persistent shell/file operations. Allocate a `TerminalService` per owner and close it after use. It owns a worker and native PTY helper threads, not a kernel or frontend session.

每个插件把静态配置保存在源码旁受版本管理的 `.lp` 原包中。`npm run build` 从原包复制出 `plugins/*.lp`，并且只替换程序分区。`index.ts` 从库用 LP 加载库模块。模型卡和上下文长度规则放在对应模型插件包中。四种模型接口使用 Node HTTP/SSE；凭据通过 `context.secrets` 或显式 API key 传入。测试使用本地 HTTP 替换。

`run_code` accepts TypeScript/JavaScript, transpiles it and executes it in Pi Codemode's QuickJS worker. Use `await tools.name({...})`, `text(value)` or `return value`; host tools are explicit. Timeouts and cancellation terminate execution. No filesystem/process globals are exposed inside the VM.

Docker workspaces use Docker CLI with `node:24-slim` and npm packages. MCPHub uses the official Streamable HTTP TypeScript client. Pi's existing in-process JavaScript library and TSX interfaces are retained; the old pipe entry is removed.

Context functions are direct typed exports. Group loaders accept `{operation, args}` with explicit function names and positional argument arrays; callbacks/options are supplied by the in-process caller. Old source/signature introspection is gone.

Windows sandbox uses Koffi ACL/restricted-token operations adapted from DeepSeek Harness; see `sandbox/sandbox-windows-acl/LICENSE.deepseek`. Windows enforcement remains partial: restricted tokens do not restrict reads/network, and ambient Everyone ACEs/hard links limit write confinement. Missing confined backends fail closed. Existing unsupported terminal desktop/preview backends and standalone V4A patching remain unavailable.

The [file map](../docs/capability-ts-migration-map.json) records all 163 owned Python sources, their replacements and retired connection tests. This map is traceability, not a line/branch coverage percentage. JSON, Markdown, images and TSX remain resources.

插件可通过 `context.progress({kind:"diagnostic", ...})` 上报诊断批次。投递失败只计数，不会关闭业务连接。

