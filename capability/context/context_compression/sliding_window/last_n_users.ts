import type { Message, Predicate, Anchor } from "../../types.js";
export function ensure_last_n_user_messages_in_tail(
  messages: Message[],
  cut_index: number,
  head_end: number,
  count: number,
  options: {
    is_actionable_user_turn: Predicate;
    is_synthetic_compression_user_turn: Predicate;
    ensure_last_user_message_in_tail: Anchor;
  },
): number {
  if (count <= 1)
    return options.ensure_last_user_message_in_tail(
      messages,
      cut_index,
      head_end,
    );
  const indices: number[] = [];
  for (let i = messages.length - 1; i >= head_end; i--)
    if (
      options.is_actionable_user_turn(messages[i]) &&
      !options.is_synthetic_compression_user_turn(messages[i])
    )
      indices.push(i);
  if (!indices.length) return cut_index;
  const target = indices.length < count ? indices.at(-1)! : indices[count - 1];
  return target >= cut_index ? cut_index : Math.max(target, head_end + 1);
}
