import { DependencyUnavailable, type CapabilityContext } from "../types.js";
export const SPAN = 6;
interface Selector {
  memory: string;
  kind: string;
  start: number | null;
  end: number | null;
}
export function parse_selector(selector: string): Selector[] {
  return selector
    .trim()
    .split(/\s+/)
    .filter(Boolean)
    .map((part) => {
      const match =
        /^(?:(.+)\/)?(message|system|model|tool|user)(?:\/(\d+)(?:-(\d+))?)?$/.exec(
          part,
        );
      if (!match) throw new Error(`Bad address: ${part}`);
      const start = match[3] == null ? null : Number(match[3]),
        end = match[4] == null ? start : Number(match[4]);
      if (start !== null && end !== null && end < start)
        throw new Error(`Bad address: ${part}`);
      return { memory: match[1] || "", kind: match[2], start, end };
    });
}
const span = (s: Selector, start: number, end: number) =>
  `${s.memory ? s.memory + "/" : ""}${s.kind}/${start}-${end}`;
const bounded = (selectors: Selector[]) =>
  selectors.length > 0 &&
  selectors.every(
    (s) => s.start !== null && s.end !== null && s.end - s.start + 1 <= SPAN,
  );
function notice(kept: string, omitted: string): string {
  return `The current context is outside the scheduler's range. This page will use ${kept || "this question"}. Left out: ${omitted || "rows outside this page"}. If these rows cannot complete the current task accurately, do not guess. Ask for another address of at most ${SPAN} rows.`;
}
export function clamp_selector(
  question_address: string,
  selector = "",
): [string, string] {
  const named = selector.trim(),
    parsed = named ? parse_selector(named) : [];
  if (named && bounded(parsed)) {
    const omitted = parsed
      .filter((s) => s.start !== null && s.start > 0)
      .map((s) => span(s, 0, s.start! - 1))
      .join(" ");
    return [named, omitted ? notice(named, omitted) : ""];
  }
  const question = parse_selector(question_address)
    .filter((s) => s.kind === "message")
    .at(-1);
  if (!question || question.end === null)
    return ["", named ? notice("", named) : ""];
  const end = question.end,
    start = Math.max(0, end - SPAN + 1),
    kept = span(question, start, end);
  if (!named && !start) return [kept, ""];
  const omitted = parsed.flatMap((s) => {
    if (s.kind !== "message" || s.start === null || s.end === null)
      return [
        s.start === null
          ? `${s.memory ? s.memory + "/" : ""}${s.kind}`
          : span(s, s.start, s.end!),
      ];
    return [
      ...(s.start < start ? [span(s, s.start, start - 1)] : []),
      ...(s.end > end ? [span(s, end + 1, s.end)] : []),
    ];
  });
  if (
    start > 0 &&
    !omitted.some((part) => part.endsWith(`message/0-${start - 1}`))
  )
    omitted.unshift(span(question, 0, start - 1));
  return [kept, notice(kept, omitted.join(" "))];
}
export async function read_selector(
  selector: string,
  context: CapabilityContext,
): Promise<unknown> {
  if (!bounded(parse_selector(selector))) throw new Error(notice("", selector));
  if (!context.memory) throw new DependencyUnavailable("memory.read");
  return context.memory.read(selector);
}
