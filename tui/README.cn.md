# Standalone TUI

The terminal renders the existing blue screen and retains editor/history, clipboard, scrolling, selection and help. It shows “未连接”. Submitted business requests stay offline and do not spawn a kernel process.

Run `npm ci` from the repository root, then `npm run tui` or `node tui/bin.js`. Node.js 24 is required. `linope.cmd` uses this Node entrypoint. `desktop` opens the independent Electron interface.

The old link/session and protocol modules are removed. `state.ts` contains local view projections; no transport calls its reducer. Rendering/editor checks remain in the `*.check.ts` files.
