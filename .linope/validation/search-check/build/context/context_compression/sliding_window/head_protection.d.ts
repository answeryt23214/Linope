import type { Message, Predicate } from "../../types.js";
interface Options {
    compression_count?: number;
    previous_summary?: string;
    is_context_summary_message: Predicate;
    probe_extra_messages: number;
}
export declare function restart_handoff_probe_bounds(messages: Message[], protect_first_n: number, options: {
    probe_extra_messages: number;
}): [number, number];
export declare function effective_protect_first_n(messages: Message[], protect_first_n: number, options: Options): number;
export declare function protect_head_size(messages: Message[], protect_first_n: number, options: Options): number;
export {};
