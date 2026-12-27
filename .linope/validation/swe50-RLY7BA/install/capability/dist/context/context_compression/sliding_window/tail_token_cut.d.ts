import type { Message, Boundary, Anchor } from "../../types.js";
interface Options {
    token_budget: number;
    protect_last_n: number;
    estimate_message_tokens: (message: Message) => number;
    align_boundary_backward: Boundary;
    align_boundary_forward: Boundary;
    ensure_last_user_message_in_tail: Anchor;
    ensure_last_assistant_message_in_tail: Anchor;
    min_tail_user_messages?: number;
    ensure_last_n_user_messages_in_tail?: (messages: Message[], cut: number, head: number, count: number) => number;
    max_tail_message_floor?: number;
}
export declare function find_tail_cut_by_tokens(messages: Message[], head_end: number, o: Options): number;
export {};
