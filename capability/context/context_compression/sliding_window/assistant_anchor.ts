import type { Message, Predicate, Boundary } from "../../types.js";
interface Options {
  is_context_summary_content: (value: unknown) => boolean;
  is_context_summary_message: Predicate;
  align_boundary_backward: Boundary;
}
export function find_last_assistant_message_index(
  messages: Message[],
  head_end: number,
  options: Omit<Options, "align_boundary_backward">,
): number {
  let last = -1;
  for (let i = messages.length - 1; i >= head_end; i--) {
    const m = messages[i];
    if (
      m.role !== "assistant" ||
      options.is_context_summary_content(m.content) ||
      options.is_context_summary_message(m)
    )
      continue;
    if (last < 0) last = i;
    if (typeof m.content === "string" && m.content.trim()) return i;
    if (
      Array.isArray(m.content) &&
      m.content.some(
        (p) =>
          p &&
          typeof p === "object" &&
          typeof (p.text || p.content) === "string" &&
          (p.text || p.content).trim(),
      )
    )
      return i;
  }
  return last;
}
export function ensure_last_assistant_message_in_tail(
  messages: Message[],
  cut_index: number,
  head_end: number,
  options: Options,
): number {
  const last = find_last_assistant_message_index(messages, head_end, options);
  return last < 0 || last >= cut_index
    ? cut_index
    : Math.max(options.align_boundary_backward(messages, last), head_end + 1);
}
