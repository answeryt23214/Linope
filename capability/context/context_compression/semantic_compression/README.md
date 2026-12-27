> Current contract: Node.js 24, static TypeScript exports, explicit dependencies. Kernel and UI remain disconnected. See [capability API](../../../README.md).

# Semantic compression atomic functions

English | [中文](README.cn.md)

Small deterministic functions over `Message[]` messages. The static group loader selects an explicit `{operation,args}` entry. A host may also import the functions and pass callbacks. No function imports another module in this directory, `sliding_window`, or `summary_compression`.

## Contracts

- Message transformations accept and return `Message[]`.
- No function imports another project module or another function in this directory.
- No function imports `sliding_window` or `summary_compression`.
- Token counting is not implemented here. The Host injects
  `estimate_messages(Message[]) -> int`.
- Summaries, markers, selection rules and policy decisions can be injected.
- A no-op normally returns the original list object, allowing the Host to
  detect committed rewrites by identity.
- Functions shallow-copy only rewritten messages/calls and do not mutate input.

## Atomic functions

- `tool_result_dedup.ts`: keeps the newest full copy of identical string tool
  results and replaces older copies with a back-reference.
- `tool_result_summary.ts`: safe one-line summaries for common tools plus a
  never-raise fallback; also exposes callback-driven result replacement.
- `json_args_truncation.ts`: recursively truncates string leaves after parsing
  JSON, preserving valid JSON and leaving malformed arguments unchanged.
- `old_tool_result_demotion.ts`: demotes Host-selected old results using
  injected summary, image and protection callbacks.
- `protected_tail_pressure.ts`: demotes protected-tail results until an
  injected estimator reports that the tail is below its soft limit.
- `proactive_prune_gate.ts`: applies trigger, eligibility and measured reclaim
  gates before committing a prompt-cache-breaking proactive prune.
- `tool_pair_sanitizer.ts`: removes orphan tool results and strips tool calls
  that have no matching result.
- `media_stripping.ts`: replaces image parts and strips images older than the
  newest image-bearing user message.
- `skill_view_guard.ts`: recognizes `skill_view` calls, computes protected skill
  names, creates a demotion-protection callback and collects ghost markers.
- `deterministic_pipeline.ts`: optional callback-only multi-pass runner. It
  imports no plugin and contains no policy.

## Host composition

The host owns configuration and imports the functions it wants. It creates
closures for boundaries and policies, then passes them to the callback-only
pipeline in this order:

1. Deduplicate tool results.
2. Compute the protected-tail boundary.
3. Build `skill_view` protection from the original/current messages.
4. Demote old tool results outside the boundary.
5. Truncate old JSON tool arguments.
6. Run protected-tail pressure demotion with the Host estimator.
7. Sanitize tool call/result pairs.
8. Strip historical media.
9. Collect ghost-skill markers before semantic summarization and inject any
   missing markers into the Host-produced summary.

The proactive path should build steps 1, 4 and 5 as a candidate inside
`commit_proactive_prune`. That plugin estimates the actual before/after lists
and returns the original object unless the reclaim threshold is met.

Example Host wiring (illustrative only):

```typescript
const compressed = run_deterministic_pipeline(messages, {passes: [
  rows => deduplicate_tool_results(rows),
  rows => demote_old_tool_results(rows, {
    should_demote: index => index < protectedStart,
    summary_callback: default_tool_result_summary,
  }),
  rows => truncate_tool_call_arguments(rows),
  sanitize_tool_pairs,
  strip_historical_media,
]});
```

The names in this example are deliberately not re-exported through an
`__init__`, facade or host module. The Host imports each atomic plugin directly.

## Known Limitations and Deferred Work

- **No pipeline is registered** — `deterministic_pipeline.ts` runs the callbacks it is given and imports no sibling. `load` on this package still selects one function by argument names.
- **Token counting is injected** — the functions call `estimate_messages` when the host passes it. This directory does not count tokens itself.
