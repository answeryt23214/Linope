import type { Message, Predicate, Boundary } from "../../types.js";
interface Options {
    is_context_summary_content: (value: unknown) => boolean;
    is_context_summary_message: Predicate;
    align_boundary_backward: Boundary;
}
export declare function find_last_assistant_message_index(messages: Message[], head_end: number, options: Omit<Options, "align_boundary_backward">): number;
export declare function ensure_last_assistant_message_in_tail(messages: Message[], cut_index: number, head_end: number, options: Options): number;
export {};
