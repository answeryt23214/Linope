import type { Message, Predicate, Boundary } from "../../types.js";
export interface UserOptions {
  is_actionable_user_turn: Predicate;
  is_synthetic_compression_user_turn: Predicate;
  find_turn_pair_end: Boundary;
}
export function find_last_user_message_index(
  messages: Message[],
  head_end: number,
  options: Pick<
    UserOptions,
    "is_actionable_user_turn" | "is_synthetic_compression_user_turn"
  >,
): number {
  for (let i = messages.length - 1; i >= head_end; i--)
    if (
      options.is_actionable_user_turn(messages[i]) &&
      !options.is_synthetic_compression_user_turn(messages[i])
    )
      return i;
  return -1;
}
export function ensure_last_user_message_in_tail(
  messages: Message[],
  cut_index: number,
  head_end: number,
  options: UserOptions,
): number {
  const index = find_last_user_message_index(messages, head_end, options);
  if (index < 0 || index >= cut_index) return cut_index;
  const adjusted = Math.max(index, head_end + 1);
  return adjusted > index
    ? Math.max(options.find_turn_pair_end(messages, index), head_end + 1)
    : adjusted;
}
