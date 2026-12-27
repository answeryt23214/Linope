import type { Message, Predicate } from "../../types.js";
interface Options {
    has_compressed_summary_metadata: Predicate;
    is_context_summary_content: (value: unknown) => boolean;
}
export declare function is_blank_user_turn(message: Message, options: Options): boolean;
export declare function is_actionable_user_turn(message: Message, options: Options): boolean;
export declare function blank_echo_indices_after(messages: Message[], user_index: number, options: {
    is_blank_user: Predicate;
}): Set<number>;
export {};
