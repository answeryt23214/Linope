import { isDeepStrictEqual } from "node:util";
import type { Message } from "../../types.js";
import { row, callMap, type Selection, type Summary } from "./common.js";
export function demote_old_tool_results(
  messages: Message[],
  o: {
    should_demote: Selection;
    summary_callback: Summary;
    image_part_callback?: (parts: unknown[]) => unknown[] | null;
    protect_callback?: (
      index: number,
      name: string,
      args: string,
      message: Message,
    ) => boolean;
  },
): Message[] {
  const calls = callMap(messages);
  let changed = false;
  const result = messages.map((m, i) => {
    if (m.role !== "tool" || !o.should_demote(i, m)) return m;
    let replacement: unknown = m.content;
    if (Array.isArray(m.content) && o.image_part_callback) {
      const v = o.image_part_callback(m.content);
      if (v !== null) replacement = v;
    } else if (row(m.content)._multimodal)
      replacement = `[screenshot removed] ${String(row(m.content).text_summary || "[screenshot removed to save context]").slice(0, 200)}`;
    else if (typeof m.content === "string" && m.content) {
      const [name, args] = calls.get(String(m.tool_call_id || "")) ?? [
        "unknown",
        "",
      ];
      if (!o.protect_callback?.(i, name, args, m))
        replacement = o.summary_callback(name, args, m.content);
    }
    if (isDeepStrictEqual(replacement, m.content)) return m;
    changed = true;
    return { ...m, content: replacement };
  });
  return changed ? result : messages;
}
