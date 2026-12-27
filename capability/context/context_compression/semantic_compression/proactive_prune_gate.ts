import { isDeepStrictEqual } from "node:util";
import type { Message } from "../../types.js";
export function commit_proactive_prune(
  messages: Message[],
  o: {
    current_tokens: number;
    trigger_tokens: number;
    min_reclaim_tokens: number;
    build_candidate: (m: Message[]) => Message[];
    estimate_messages: (m: Message[]) => number;
    eligibility_callback?: (m: Message[]) => boolean;
  },
): Message[] {
  if (
    o.trigger_tokens <= 0 ||
    o.current_tokens < o.trigger_tokens ||
    (o.eligibility_callback && !o.eligibility_callback(messages))
  )
    return messages;
  const candidate = o.build_candidate(messages);
  if (candidate === messages || isDeepStrictEqual(candidate, messages))
    return messages;
  return o.estimate_messages(messages) - o.estimate_messages(candidate) <
    Math.max(0, o.min_reclaim_tokens)
    ? messages
    : candidate;
}
