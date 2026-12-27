import type { Message, Predicate } from "../../types.js";
export const HEADING = "## Historical Task Snapshot";
export interface GroundingOptions {
  is_real_user: Predicate;
  content_text: (v: unknown) => string;
  redactor: (s: string) => string;
  max_chars?: number;
}
export function latest_task_snapshot(
  messages: Message[],
  o: GroundingOptions,
): string | null {
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (m.role !== "user" || !o.is_real_user(m)) continue;
    let text = o
      .redactor(o.content_text(m.content))
      .trim()
      .replace(/\s+/g, " ");
    if (!text) continue;
    const maximum = o.max_chars ?? 1400;
    if (text.length > maximum)
      text =
        text.slice(0, Math.max(maximum - 15, 0)).trimEnd() + " ...[truncated]";
    return `User asked (deterministic, from compacted turns): ${JSON.stringify(text)}\nHistorical only; newer protected-tail messages win.`;
  }
  return null;
}
export function ground_latest_task(
  summary: string,
  messages: Message[],
  o: GroundingOptions,
): string {
  const snapshot = latest_task_snapshot(messages, o);
  if (!snapshot) return summary;
  const replacement = `${HEADING}\n${snapshot}\n\n`,
    regex = /^## Historical Task Snapshot\s*\n.*?(?=^##\s|(?![\s\S]))/ms;
  return (
    regex.test(summary)
      ? summary.replace(regex, () => replacement)
      : replacement + summary
  ).trim();
}
