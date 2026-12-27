import type { Message } from "../../types.js";
function carried_sources(message: Message): unknown {
  return message.sources ?? message.depends_on ?? message.producer;
}

export function run_deterministic_pipeline(
  messages: Message[],
  options: { passes: Iterable<(messages: Message[]) => Message[]> },
): Message[] {
  const origins = messages.map(carried_sources);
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
  return current.map((message, index) => {
    const sources = carried_sources(message) ?? origins[index];
    return sources === undefined ? message : { ...message, sources };
  });
}
