# Pi business library

`loop.mjs` retains Pi's in-process session, extensions, tools and transcript. `index.ts` supplies model calls through explicit `context.model` and progress through `context.progress`. The kernel/frontend pipe entry and runtime dependency installer are removed.

Pi package versions are pinned in the capability package. `desktop.tsx` is retained and offline. Tests exercise tool execution, continuity and local MCP/OAuth replacements. See [capability API](../../README.md).
