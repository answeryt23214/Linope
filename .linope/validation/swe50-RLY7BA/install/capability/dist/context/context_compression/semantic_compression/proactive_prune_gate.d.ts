import type { Message } from "../../types.js";
export declare function commit_proactive_prune(messages: Message[], o: {
    current_tokens: number;
    trigger_tokens: number;
    min_reclaim_tokens: number;
    build_candidate: (m: Message[]) => Message[];
    estimate_messages: (m: Message[]) => number;
    eligibility_callback?: (m: Message[]) => boolean;
}): Message[];
