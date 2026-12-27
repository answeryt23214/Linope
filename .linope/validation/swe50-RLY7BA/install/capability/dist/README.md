# Independent capability package

Requires Node.js 24. From this directory run `npm ci`, `npm run check`, `npm run build`, and `npm test`. The package owns business functions and static declarations; no kernel/frontend transport is attached.

```typescript
import {createCapability, resolve_policy, SandboxFileAccess} from '@linope/capability';
const cwd = process.cwd();
const context = {cwd, files: new SandboxFileAccess(await resolve_policy({scope:'workspace', mode:'read-only', cwd}))};
const read = createCapability('tools.read', context);
const result = await read.load('tool', {file_path:'README.md'});
```

Every module exposes async `load(kind, body, callParams, context)`. `types.ts` defines explicit file, credential, command, model, memory, tool, question and progress dependencies. Missing required dependencies fail explicitly. `createCapability(name, context)` retains per-caller state for persistent shell/file operations. Allocate a `TerminalService` per owner and close it after use. It owns a worker and native PTY helper threads, not a kernel or frontend session.

Each plugin keeps its static configuration in a versioned `.lp` original beside the source. `npm run build` copies those originals into `plugins/*.lp` and replaces only the program section. `index.ts` loads library modules from the library LP packages. Model cards and context limits live in the model plugin packages. Four model interfaces use Node HTTP/SSE; pass credentials through `context.secrets` or an explicit API-key argument. Tests use local HTTP replacements.

`run_code` accepts TypeScript/JavaScript, transpiles it and executes it in Pi Codemode's QuickJS worker. Use `await tools.name({...})`, `text(value)` or `return value`; host tools are explicit. Timeouts and cancellation terminate execution. No filesystem/process globals are exposed inside the VM.

Docker workspaces use Docker CLI with `node:24-slim` and npm packages. MCPHub uses the official Streamable HTTP TypeScript client. Pi's existing in-process JavaScript library and TSX interfaces are retained; the old pipe entry is removed.

Context functions are direct typed exports. Group loaders accept `{operation, args}` with explicit function names and positional argument arrays; callbacks/options are supplied by the in-process caller. Old source/signature introspection is gone.

Windows sandbox uses Koffi ACL/restricted-token operations adapted from DeepSeek Harness; see `sandbox/sandbox-windows-acl/LICENSE.deepseek`. Windows enforcement remains partial: restricted tokens do not restrict reads/network, and ambient Everyone ACEs/hard links limit write confinement. Missing confined backends fail closed. Existing unsupported terminal desktop/preview backends and standalone V4A patching remain unavailable.

The [file map](../docs/capability-ts-migration-map.json) records all 163 owned Python sources, their replacements and retired connection tests. This map is traceability, not a line/branch coverage percentage. JSON, Markdown, images and TSX remain resources.

Plugins may send diagnostic batches through `context.progress({kind:"diagnostic", ...})`. Delivery failures are counted and do not close the business connection.

