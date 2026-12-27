import type { Message } from "../../types.js";
export function find_turn_pair_end(
  messages: Message[],
  user_index: number,
): number {
  let index = user_index + 1;
  if (index >= messages.length || messages[index].role !== "assistant")
    return index;
  index++;
  while (index < messages.length && messages[index].role === "tool") index++;
  return index;
}
