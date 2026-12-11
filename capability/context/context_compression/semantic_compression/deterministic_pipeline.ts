import type { Message } from "../../types.js";
export function run_deterministic_pipeline(
  messages: Message[],
  options: { passes: Iterable<(messages: Message[]) => Message[]> },
): Message[] {
  let current = messages;
  for (const pass of options.passes) {
    const candidate = pass(current);
    if (
      !Array.isArray(candidate) ||
      candidate.some(
        (item) => !item || typeof item !== "object" || Array.isArray(item),
      )
    )
      throw new TypeError("compression pass must return Message[]");
    current = candidate;
  }
  return current;
}
