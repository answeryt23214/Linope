import type { Message } from "../../types.js";
export function align_boundary_forward(
  messages: Message[],
  index: number,
): number {
  while (index < messages.length && messages[index].role === "tool") index++;
  return index;
}
export function align_boundary_backward(
  messages: Message[],
  index: number,
): number {
  if (index <= 0 || index >= messages.length) return index;
  let check = index - 1;
  while (check >= 0 && messages[check].role === "tool") check--;
  const calls = messages[check]?.tool_calls;
  return check >= 0 &&
    messages[check].role === "assistant" &&
    Array.isArray(calls) &&
    calls.length
    ? check
    : index;
}
