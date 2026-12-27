import type { Message, Predicate, Boundary } from "../../types.js";
export interface UserOptions {
    is_actionable_user_turn: Predicate;
    is_synthetic_compression_user_turn: Predicate;
    find_turn_pair_end: Boundary;
}
export declare function find_last_user_message_index(messages: Message[], head_end: number, options: Pick<UserOptions, "is_actionable_user_turn" | "is_synthetic_compression_user_turn">): number;
export declare function ensure_last_user_message_in_tail(messages: Message[], cut_index: number, head_end: number, options: UserOptions): number;
