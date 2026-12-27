import type { Message, Predicate } from "../../types.js";
interface Options {
  compression_count?: number;
  previous_summary?: string;
  is_context_summary_message: Predicate;
  probe_extra_messages: number;
}
export function restart_handoff_probe_bounds(
  messages: Message[],
  protect_first_n: number,
  options: { probe_extra_messages: number },
): [number, number] {
  if (!messages.length || protect_first_n <= 0) return [0, 0];
  const start = messages[0].role === "system" ? 1 : 0;
  return [
    start,
    Math.min(
      messages.length,
      start + protect_first_n + options.probe_extra_messages,
    ),
  ];
}
export function effective_protect_first_n(
  messages: Message[],
  protect_first_n: number,
  options: Options,
): number {
  if ((options.compression_count || 0) >= 1 || options.previous_summary)
    return 0;
  if (messages.length && protect_first_n > 0) {
    const [start, end] = restart_handoff_probe_bounds(
      messages,
      protect_first_n,
      options,
    );
    if (messages.slice(start, end).some(options.is_context_summary_message))
      return 0;
  }
  return protect_first_n;
}
export function protect_head_size(
  messages: Message[],
  protect_first_n: number,
  options: Options,
): number {
  return (
    (messages[0]?.role === "system" ? 1 : 0) +
    effective_protect_first_n(messages, protect_first_n, options)
  );
}
