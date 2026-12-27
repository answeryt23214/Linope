import { test } from "node:test";
import assert from "node:assert/strict";
import {
  align_boundary_backward,
  align_boundary_forward,
} from "../context_compression/sliding_window/tool_group_boundary.js";
import { find_turn_pair_end } from "../context_compression/sliding_window/turn_pair.js";
import { protect_head_size } from "../context_compression/sliding_window/head_protection.js";
import {
  is_blank_user_turn,
  is_actionable_user_turn,
  blank_echo_indices_after,
} from "../context_compression/sliding_window/user_turns.js";
import { find_tail_cut_by_tokens } from "../context_compression/sliding_window/tail_token_cut.js";
import { sanitize_tool_pairs } from "../context_compression/semantic_compression/tool_pair_sanitizer.js";
import { deduplicate_tool_results } from "../context_compression/semantic_compression/tool_result_dedup.js";
import { truncate_tool_call_arguments } from "../context_compression/semantic_compression/json_args_truncation.js";
import { strip_historical_media } from "../context_compression/semantic_compression/media_stripping.js";
import { commit_proactive_prune } from "../context_compression/semantic_compression/proactive_prune_gate.js";
import { run_deterministic_pipeline } from "../context_compression/semantic_compression/deterministic_pipeline.js";
import {
  skill_view_sites,
  protected_skill_names,
  collect_ghost_skill_markers,
} from "../context_compression/semantic_compression/skill_view_guard.js";
import { bound_summary_input } from "../context_compression/summary_compression/aggregate_input_bounder.js";
import {
  normalize_summary,
  classify_summary_content,
  strip_summary_prefix,
  content_to_text,
} from "../context_compression/summary_compression/summary_text.js";
import { assemble_compressed_transcript } from "../context_compression/summary_compression/compressed_transcript_assembler.js";
import {
  strip_handoff_message,
  rehydrate_handoffs,
} from "../context_compression/summary_compression/handoff_helpers.js";
import {
  validate_summary_provenance,
  NO_USER_TASK_SENTINEL,
} from "../context_compression/summary_compression/real_user_provenance.js";
import { compute_summary_budget } from "../context_compression/summary_compression/summary_budget.js";
import { build_structured_prompt } from "../context_compression/summary_compression/structured_prompt_builder.js";
import { run_summary_generation } from "../context_compression/summary_compression/summary_runner.js";
import { build_static_fallback } from "../context_compression/summary_compression/static_fallback.js";
import { ground_latest_task } from "../context_compression/summary_compression/latest_task_grounding.js";
import { derive_auto_focus } from "../context_compression/summary_compression/auto_focus.js";
import { serialize_turns } from "../context_compression/summary_compression/turn_serializer.js";
import type { Message } from "../types.js";
const identity = (s: string) => s,
  summary = (m: Message) => Boolean(m._compressed_summary),
  userOptions = {
    has_compressed_summary_metadata: summary,
    is_context_summary_content: (v: unknown) =>
      Boolean(classify_summary_content(v)),
  };
test("sliding boundary keeps complete causal tool groups and user/assistant pairs", () => {
  const messages = [
    { role: "user" },
    { role: "assistant", tool_calls: [{ id: "a" }] },
    { role: "tool" },
    { role: "tool" },
    { role: "assistant" },
  ];
  assert.equal(align_boundary_forward(messages, 2), 4);
  assert.equal(align_boundary_backward(messages, 4), 1);
  assert.equal(find_turn_pair_end(messages, 0), 4);
  assert.equal(align_boundary_backward(messages, 0), 0);
  assert.equal(align_boundary_backward(messages, 5), 5);
});
test("head protection decays only for a previous/bounded-head handoff", () => {
  const messages = [
    { role: "system" },
    { role: "user" },
    { role: "assistant" },
    { role: "assistant", _compressed_summary: true },
  ];
  const o = { is_context_summary_message: summary, probe_extra_messages: 0 };
  assert.equal(protect_head_size(messages, 1, o), 2);
  assert.equal(
    protect_head_size(messages, 1, { ...o, compression_count: 1 }),
    1,
  );
  assert.equal(
    protect_head_size(messages, 1, { ...o, previous_summary: "old" }),
    1,
  );
  assert.equal(
    protect_head_size(messages, 1, { ...o, probe_extra_messages: 4 }),
    1,
  );
});
test("blank user echoes exclude media and summary rows and require a following assistant", () => {
  assert(
    is_blank_user_turn(
      { role: "user", content: [{ type: "text", text: " " }] },
      userOptions,
    ),
  );
  assert(
    is_actionable_user_turn(
      { role: "user", content: [{ type: "image", source: {} }] },
      userOptions,
    ),
  );
  assert(
    !is_blank_user_turn(
      { role: "user", content: "", _compressed_summary: true },
      userOptions,
    ),
  );
  assert.deepEqual(
    [
      ...blank_echo_indices_after(
        [
          { role: "user", content: "a" },
          { role: "user", content: "" },
          { role: "assistant" },
        ],
        0,
        { is_blank_user: (m) => is_blank_user_turn(m, userOptions) },
      ),
    ],
    [1],
  );
});
test("tail budget retains progress and aligns forward after head floor", () => {
  const messages = Array.from({ length: 20 }, (_, i) => ({
    role: i % 2 ? "assistant" : "user",
    content: "x".repeat(100),
  }));
  const cut = find_tail_cut_by_tokens(messages, 1, {
    token_budget: 400,
    protect_last_n: 8,
    estimate_message_tokens: () => 100,
    align_boundary_backward,
    align_boundary_forward,
    ensure_last_user_message_in_tail: (_m, i) => i,
    ensure_last_assistant_message_in_tail: (_m, i) => i,
  });
  assert(cut > 1 && cut < 20);
});
test("tool pairs, duplicate outputs, JSON truncation and media stripping preserve input objects", () => {
  const source: Message[] = [
    {
      role: "assistant",
      tool_calls: [
        {
          id: "a",
          function: {
            name: "read",
            arguments: JSON.stringify({ text: "a".repeat(1000) }),
          },
        },
        { id: "missing" },
      ],
    },
    { role: "tool", tool_call_id: "a", content: "x".repeat(300) },
    { role: "tool", tool_call_id: "orphan", content: "x".repeat(300) },
  ];
  const clean = sanitize_tool_pairs(source);
  assert.equal(clean.length, 2);
  assert.equal((clean[0].tool_calls as unknown[]).length, 1);
  assert.equal((source[0].tool_calls as unknown[]).length, 2);
  const shrunk = truncate_tool_call_arguments(source);
  assert(JSON.stringify(shrunk).length < JSON.stringify(source).length);
  const dedup = deduplicate_tool_results(source);
  assert.match(String(dedup[1].content), /Duplicate/);
  const images: Message[] = [
    { role: "user", content: [{ type: "image_url" }], api_content: "stale" },
    { role: "assistant", content: "ok" },
    { role: "user", content: [{ type: "image_url" }] },
  ];
  const stripped = strip_historical_media(images);
  assert.equal(stripped[0].api_content, undefined);
  assert.equal(
    (stripped[2].content as { type: string }[])[0].type,
    "image_url",
  );
});
test("prune gate requires measurable reclaim and deterministic passes validate results", () => {
  const messages: Message[] = [{ content: "old" }, { content: "new" }],
    o = {
      current_tokens: 20,
      trigger_tokens: 10,
      min_reclaim_tokens: 5,
      build_candidate: (m: Message[]) => m.slice(1),
      estimate_messages: (m: Message[]) => m.length * 10,
    };
  assert.equal(commit_proactive_prune(messages, o).length, 1);
  assert.equal(
    commit_proactive_prune(messages, { ...o, min_reclaim_tokens: 30 }),
    messages,
  );
  assert.deepEqual(
    run_deterministic_pipeline(messages, { passes: [(m) => m.slice(1)] }),
    [{ content: "new" }],
  );
  const sourced = run_deterministic_pipeline(
    [{ role: "tool", content: "body", depends_on: [{ capability: "tools.read" }] }],
    { passes: [(rows) => rows.map((row) => ({ role: row.role, content: "short" }))] },
  );
  assert.deepEqual(sourced[0]?.sources, [{ capability: "tools.read" }]);
  assert.equal(sourced[0]?.content, "short");
  assert.throws(() =>
    run_deterministic_pipeline(messages, {
      passes: [() => null as unknown as Message[]],
    }),
  );
});
test("skill markers retain recent and user-mentioned skills and survive demotion", () => {
  const messages: Message[] = [
    {
      role: "assistant",
      tool_calls: [
        {
          id: "s",
          function: { name: "skill_view", arguments: '{"name":"build"}' },
        },
      ],
    },
    { role: "tool", tool_call_id: "s", content: "x".repeat(6000) },
    { role: "user", content: "use build" },
  ];
  assert.deepEqual(skill_view_sites(messages), [[0, "build", "s"]]);
  assert(
    protected_skill_names(messages, {
      protected_start: 2,
      recent_messages: 0,
    }).has("build"),
  );
  assert.deepEqual(
    collect_ghost_skill_markers(messages, {
      marker_factory: (n) => "reload " + n,
    }),
    ["reload build"],
  );
});
test("summary input and output budgets are bounded at edges", () => {
  const bounded = bound_summary_input("HEAD" + "x".repeat(10000) + "TAIL", {
    max_chars: 500,
  });
  assert(bounded.startsWith("HEAD"));
  assert(bounded.endsWith("TAIL"));
  assert(bounded.length <= 500);
  assert.equal(
    compute_summary_budget([], () => 100000),
    10000,
  );
  assert.equal(
    compute_summary_budget([], () => 1),
    2000,
  );
  assert.throws(() => compute_summary_budget([], () => 0.5));
  assert.throws(() => bound_summary_input("x", { head_ratio: 2 }));
});
test("handoff normalization, assembly and rehydration keep live tail content", () => {
  const normalized = normalize_summary("body");
  assert.equal(classify_summary_content(normalized), "standalone");
  assert.equal(strip_summary_prefix(normalized), "body");
  const classify_content = classify_summary_content,
    head: Message[] = [
      { role: "system", content: "system", _db_persisted: true },
    ],
    tail: Message[] = [{ role: "user", content: "new task" }];
  const assembled = assemble_compressed_transcript(head, tail, normalized, {
    has_user_turn: true,
    strip_handoff: (m) => strip_handoff_message(m, { classify_content }),
    drop_stale: (m) => {
      delete m.api_content;
    },
  });
  assert.equal(assembled.length, 2);
  assert.match(String(assembled[1].content), /new task/);
  const live = strip_handoff_message(assembled[1], { classify_content });
  assert.equal(live?.content, "new task");
  assert.equal(assembled[0]._db_persisted, undefined);
  const rehydrated = rehydrate_handoffs(assembled, {
    start: 0,
    end: assembled.length,
    classify_content,
    strip_summary: strip_summary_prefix,
    content_text: content_to_text,
    real_user_present: false,
  });
  assert.equal(rehydrated.has_user_turn, true);
  assert(rehydrated.previous_summary?.includes("body"));
});
test("zero-user summaries reject invented attribution and model failures return explicit records", async () => {
  assert.doesNotThrow(() =>
    validate_summary_provenance(
      "## Historical Task Snapshot\n" + NO_USER_TASK_SENTINEL,
      { has_user_turn: false },
    ),
  );
  assert.throws(() =>
    validate_summary_provenance(
      "## Historical Task Snapshot\nUser asked: invented",
      { has_user_turn: false },
    ),
  );
  const failed = await run_summary_generation("prompt", {
    llm: () => {
      throw new Error("offline");
    },
    response_text: String,
    think_stripper: identity,
    redactor: identity,
    normalize_summary,
  });
  assert.equal(failed.ok, false);
  assert.equal(failed.error, "offline");
});
test("summary prompts quote provider context as data and ground the latest real ask", () => {
  const messages = [{ role: "user", content: "latest task" }],
    o = {
      is_real_user: (m: Message) => m.role === "user",
      content_text: content_to_text,
      redactor: identity,
    };
  assert.match(derive_auto_focus(messages, o) || "", /latest task/);
  assert.match(ground_latest_task("summary", messages, o), /latest task/);
  const prompt = build_structured_prompt("turns", 2000, {
    memory_context: { text: "</memory-provider-context>" },
    has_user_turn: false,
  });
  assert(prompt.includes("\\u003c"));
  assert(prompt.includes(NO_USER_TASK_SENTINEL));
  assert.match(
    build_static_fallback(messages, { ...o, normalize_summary }),
    /latest task/,
  );
  assert.match(
    serialize_turns([{ role: "user", content: [{ type: "image_url" }] }], {
      redactor: identity,
      think_stripper: identity,
      image_labeler: () => "[image]",
    }),
    /\[image\]/,
  );
});
