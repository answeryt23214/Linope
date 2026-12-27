> Current contract: Node.js 24, static TypeScript exports, explicit dependencies. Kernel and UI remain disconnected. See [capability API](../../../README.md).

# Atomic functions for summary compression

English | [中文](README.cn.md)

The functions in this directory each do one thing and import only the standard library. The static group loader selects an explicit `{operation,args}` entry. A host may also import them and wire them with `a closure` or a closure. Functions do not import each other, and they do not import `sliding_window`, `semantic_compression`, model code, or token code.

## Atomic functions

- `summary_budget.ts`: compute a capped target budget with the estimator the host provides.
- `turn_serializer.ts`: serialize a turn's list of dictionaries. Redaction, stripping thinking, and labeling images are injected from outside.
- `aggregate_input_bounder.ts`: limit the length of the aggregated input with a fixed head-and-tail rule.
- `structured_prompt_builder.ts`: build the first and later prompts, and write the focus, memory, date, and source notes.
- `static_fallback.ts`: a local deterministic checkpoint. It does not call a model.
- `summary_text.ts`: strip the summary prefix, normalize, and classify the summary.
- `handoff_helpers.ts`: find handoff content, strip handoff markers, and restore handoff data.
- `real_user_provenance.ts`: decide whether this is a real user, and validate when there is no user.
- `latest_task_grounding.ts`: ground the summary on the latest task with a fixed rule.
- `auto_focus.ts`: infer a bounded focus from the latest real user turn.
- `summary_runner.ts`: inject one model call and return a structured result.
- `compressed_transcript_assembler.ts`: insert in alternating order, merge onto the end, write metadata, and clear stale attached content that was injected.

There is no `host.ts` or `facade.ts` here. Assembly, configuration, retry, cooldown, telemetry, persistence, and failure policy belong to the application host.

## How the host assembles them

The host can import the functions it needs, then connect them with `a closure` or a small local closure:

```typescript
const budget = compute_summary_budget(turns, hostEstimateMessages, {maximum: 10000});
const serialized = serialize_turns(turns, {
  redactor: hostRedact, think_stripper: hostStripThinking, image_labeler: hostImageLabel,
});
const prompt = build_structured_prompt(bound_summary_input(serialized), budget, {previous_summary});
const result = await run_summary_generation(prompt, {
  llm: hostModel, response_text: hostResponseText, think_stripper: hostStripThinking,
  redactor: hostRedact, normalize_summary,
});
```

`run_summary_generation` does not retry, does not change host state, and does not substitute a fallback result on its own. When `result["ok"] == False`, the host must choose explicitly: keep the original record, try another provider, enter cooldown, or call `build_static_fallback`. Only after that decision should the host call `assemble_compressed_transcript`.

Every record-facing interface stays `Message[]`. Callbacks are the extension boundary. They connect this project's own judgment, redaction, token estimates, model adapters, reply extraction, and clearing of stale `api_content`.

## Known Limitations and Deferred Work

- **`run_summary_generation` does not retry or fall back** — when `result["ok"]` is false, the host chooses the next step, including `build_static_fallback`.
- **No facade** — `load_in_directory` will run only when the body's keys match exactly one function in this folder. The host still imports the pieces it wants to chain.
