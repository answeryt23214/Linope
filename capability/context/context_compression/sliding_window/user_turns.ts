import type { Message, Predicate } from "../../types.js";
interface Options {
  has_compressed_summary_metadata: Predicate;
  is_context_summary_content: (value: unknown) => boolean;
}
export function is_blank_user_turn(
  message: Message,
  options: Options,
): boolean {
  if (
    message.role !== "user" ||
    options.has_compressed_summary_metadata(message) ||
    options.is_context_summary_content(message.content)
  )
    return false;
  const content = message.content;
  if (content == null || (typeof content === "string" && !content.trim()))
    return true;
  if (!Array.isArray(content)) return false;
  return content.every((part) => {
    if (typeof part === "string") return !part.trim();
    if (
      part &&
      typeof part === "object" &&
      ["text", "input_text"].includes(part.type)
    )
      return typeof part.text === "string" && !part.text.trim();
    return false;
  });
}
export function is_actionable_user_turn(
  message: Message,
  options: Options,
): boolean {
  return (
    message.role === "user" &&
    !options.has_compressed_summary_metadata(message) &&
    !options.is_context_summary_content(message.content) &&
    !is_blank_user_turn(message, options)
  );
}
export function blank_echo_indices_after(
  messages: Message[],
  user_index: number,
  options: { is_blank_user: Predicate },
): Set<number> {
  const indices = new Set<number>();
  if (user_index < 0) return indices;
  let i = user_index + 1;
  while (i < messages.length && options.is_blank_user(messages[i]))
    indices.add(i++);
  return indices.size && i < messages.length && messages[i].role === "assistant"
    ? indices
    : new Set();
}
