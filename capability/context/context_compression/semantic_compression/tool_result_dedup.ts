import { createHash } from "node:crypto";
import type { Message } from "../../types.js";
export const DUPLICATE_MARKER =
  "[Duplicate tool output — same content as a more recent call]";
export function deduplicate_tool_results(
  messages: Message[],
  options: { min_chars?: number; marker?: string } = {},
): Message[] {
  const seen = new Set<string>(),
    result = [...messages];
  let changed = false;
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i],
      content = m.content;
    if (
      m.role !== "tool" ||
      typeof content !== "string" ||
      content.length < (options.min_chars ?? 200)
    )
      continue;
    const hash = createHash("sha256").update(content).digest("hex");
    if (!seen.has(hash)) {
      seen.add(hash);
      continue;
    }
    result[i] = { ...m, content: options.marker ?? DUPLICATE_MARKER };
    changed = true;
  }
  return changed ? result : messages;
}
