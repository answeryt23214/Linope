import { isDeepStrictEqual } from "node:util";
export function commit_proactive_prune(messages, o) {
    if (o.trigger_tokens <= 0 ||
        o.current_tokens < o.trigger_tokens ||
        (o.eligibility_callback && !o.eligibility_callback(messages)))
        return messages;
    const candidate = o.build_candidate(messages);
    if (candidate === messages || isDeepStrictEqual(candidate, messages))
        return messages;
    return o.estimate_messages(messages) - o.estimate_messages(candidate) <
        Math.max(0, o.min_reclaim_tokens)
        ? messages
        : candidate;
}
