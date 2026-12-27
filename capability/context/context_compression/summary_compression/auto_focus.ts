import type { Message } from "../../types.js";
import type { GroundingOptions } from "./latest_task_grounding.js";
export function derive_auto_focus(
  messages: Message[],
  o: GroundingOptions & { max_turns?: number; turn_max_chars?: number },
): string | null {
  const candidates: string[] = [];
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (m.role !== "user" || !o.is_real_user(m)) continue;
    let text = o
      .redactor(o.content_text(m.content))
      .trim()
      .replace(/\s+/g, " ");
    if (!text) continue;
    const maximum = o.turn_max_chars ?? 260;
    if (text.length > maximum)
      text = text.slice(0, Math.max(maximum - 1, 0)).trimEnd() + "…";
    candidates.push(text);
    if (candidates.length >= (o.max_turns ?? 3)) break;
  }
  if (!candidates.length) return null;
  let focus =
    "Recent user focus:\n" +
    candidates
      .reverse()
      .map((item) => "- " + item)
      .join("\n");
  if (focus.length > (o.max_chars ?? 700))
    focus =
      focus.slice(0, Math.max((o.max_chars ?? 700) - 1, 0)).trimEnd() + "…";
  return focus;
}
