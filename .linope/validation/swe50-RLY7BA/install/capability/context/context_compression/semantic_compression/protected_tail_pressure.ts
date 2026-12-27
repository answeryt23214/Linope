import type { Message } from "../../types.js";
import { callMap, type Summary } from "./common.js";
export function demote_protected_tail_under_pressure(
  messages: Message[],
  o: {
    protected_start: number;
    soft_token_limit: number;
    estimate_messages: (m: Message[]) => number;
    summary_callback: Summary;
    keep_recent?: number;
    truncate_args_callback?: (m: Message[]) => Message[];
  },
): Message[] {
  if (!messages.length || o.soft_token_limit <= 0) return messages;
  const start = Math.max(0, Math.min(o.protected_start, messages.length));
  if (o.estimate_messages(messages.slice(start)) <= o.soft_token_limit)
    return messages;
  const calls = callMap(messages);
  let result = [...messages],
    changed = false;
  const end = Math.max(start, result.length - Math.max(0, o.keep_recent ?? 3));
  const candidates = result
    .map((_, i) => i)
    .filter((i) => i >= start && (i < end || result[i].role === "tool"));
  for (const i of candidates) {
    if (o.estimate_messages(result.slice(start)) <= o.soft_token_limit) break;
    const m = result[i];
    if (m.role !== "tool" || typeof m.content !== "string" || !m.content)
      continue;
    const [name, args] = calls.get(String(m.tool_call_id || "")) ?? [
        "unknown",
        "",
      ],
      replacement = o.summary_callback(name, args, m.content);
    if (replacement !== m.content) {
      result[i] = { ...m, content: replacement };
      changed = true;
    }
  }
  if (
    o.truncate_args_callback &&
    o.estimate_messages(result.slice(start)) > o.soft_token_limit
  ) {
    const truncated = o.truncate_args_callback(result);
    if (truncated !== result) {
      result = truncated;
      changed = true;
    }
  }
  return changed ? result : messages;
}
