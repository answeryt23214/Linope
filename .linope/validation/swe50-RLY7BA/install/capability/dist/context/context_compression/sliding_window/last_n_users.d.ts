import type { Message, Predicate, Anchor } from "../../types.js";
export declare function ensure_last_n_user_messages_in_tail(messages: Message[], cut_index: number, head_end: number, count: number, options: {
    is_actionable_user_turn: Predicate;
    is_synthetic_compression_user_turn: Predicate;
    ensure_last_user_message_in_tail: Anchor;
}): number;
