> Current contract: Node.js 24, static TypeScript exports, explicit dependencies. Kernel and UI remain disconnected. See [capability API](../../README.md).

# sandbox-policy — per-session sandbox policy

English | [中文](README.cn.md)

Single owner of policy resolution. The deployment default is `read-only`. Each call: approved mode > last `sandbox/mode` event > default.

| Plugin | File | Role |
|---|---|---|
| `sandbox_session_mode` | [`src/session_mode_plugin.ts`](src/session_mode_plugin.ts) | Three modes, fold, write path |
| `sandbox_policy` | [`src/sandbox_policy_plugin.ts`](src/sandbox_policy_plugin.ts) | `resolve()`; Host injects `canonical_path` and `effective_mode` |

`danger-full-access` is resolved here and skips `confine`.

## Known Limitations and Deferred Work

- **The deployment default is `read-only`** — a session with no approved mode and no `sandbox/mode` event stays read-only.
