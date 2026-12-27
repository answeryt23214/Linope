import type { Message } from "../../types.js";
import type { GroundingOptions } from "./latest_task_grounding.js";
import { row, calls, callId } from "../semantic_compression/common.js";
export function build_static_fallback(
  messages: Message[],
  o: GroundingOptions & {
    normalize_summary: (s: string) => string;
    previous_summary?: string | null;
    reason?: string | null;
    turn_max_chars?: number;
  },
): string {
  const compact = (value: unknown) => {
    let text = o.redactor(o.content_text(value)).replace(/\s+/g, " ").trim();
    const limit = o.turn_max_chars ?? 700;
    if (text.length > limit)
      text =
        text.slice(0, Math.max(limit - 15, 0)).trimEnd() + " ...[truncated]";
    return text;
  };
  const users: string[] = [],
    actions: string[] = [],
    files: string[] = [],
    blockers: string[] = [],
    recent: string[] = [],
    names = new Map<string, string>();
  for (const m of messages)
    for (const call of calls(m)) {
      const fn = row(row(call).function),
        id = callId(call);
      if (id) names.set(id, String(fn.name || "?"));
      let values: unknown;
      try {
        values = JSON.parse(String(fn.arguments || ""));
      } catch {
        values = fn.arguments;
      }
      const stack = [values];
      while (stack.length) {
        const item = stack.pop();
        if (Array.isArray(item)) stack.push(...item);
        else if (item && typeof item === "object")
          for (const [k, v] of Object.entries(item)) {
            if (
              ["path", "file_path", "workdir", "output_path"].includes(k) &&
              !files.includes(String(v))
            )
              files.push(String(v));
            stack.push(v);
          }
      }
    }
  for (const m of messages) {
    const role = String(m.role || "unknown"),
      text = compact(m.content);
    if (text) {
      recent.push(`${role.toUpperCase()}: ${text}`);
      if (recent.length > 8) recent.shift();
    }
    if (role === "user" && o.is_real_user(m) && text) users.push(text);
    else if (role === "assistant") {
      const toolNames = calls(m).map((c) =>
        String(row(row(c).function).name || "?"),
      );
      if (toolNames.length)
        actions.push("Called tool(s): " + toolNames.slice(0, 6).join(", "));
      else if (text) actions.push(text);
    } else if (role === "tool" && text) {
      actions.push(
        `${names.get(String(m.tool_call_id || "")) || "unknown"}: ${text}`,
      );
      if (/\b(error|failed|exception|traceback|timeout|fatal)\b/i.test(text))
        blockers.push(text.slice(0, 500));
    }
  }
  const bullets = (items: string[], limit: number) =>
    [...new Set(items.filter(Boolean))]
      .slice(0, limit)
      .map((item) => "- " + item)
      .join("\n") || "None.";
  const task = users.length
    ? `User asked: ${JSON.stringify(users.at(-1))}`
    : "None. This session contains no user-authored turns.";
  const previous = o.previous_summary
    ? "\n\n## Previous Summary Snapshot\n" +
      o.redactor(o.previous_summary.slice(0, 3000))
    : "";
  const body = `## Historical Task Snapshot\n${task}\n\n## Goal\nRecovered locally because summary generation was unavailable.${previous}\n\n## Constraints & Preferences\n- This fallback is deterministic and may be incomplete.\n- Verify repository and runtime state before relying on omitted details.\n\n## Completed Actions\n${bullets(actions, 12)}\n\n## Active State\nUnknown; inspect current state.\n\n## Historical In-Progress State\nUnknown; use protected recent messages as authoritative.\n\n## Blocked\n${bullets(blockers, 5)}\n\n## Key Decisions\nNone recoverable.\n\n## Resolved Questions\nNone recoverable.\n\n## Historical Pending User Asks\nNone recoverable.\n\n## Relevant Files\n${bullets(files, 12)}\n\n## Historical Remaining Work\nContinue only from the latest protected user message.\n\n## Last Dropped Turns\n${bullets(recent, 8)}\n\n## Critical Context\nFallback covered ${messages.length} compacted message(s). Reason: ${o.reason || "unknown"}.`;
  let result = o.normalize_summary(o.redactor(body.trim()));
  const maximum = o.max_chars ?? 8000;
  if (result.length > maximum)
    result =
      result.slice(0, Math.max(maximum - 32, 0)).trimEnd() +
      "\n...[fallback truncated]";
  return result;
}
