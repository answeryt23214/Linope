import type { Message, Boundary } from "../../types.js";
export declare function has_compressible_window(messages: Message[], options: {
    protect_head_size: (messages: Message[]) => number;
    align_boundary_forward: Boundary;
    find_tail_cut_by_tokens: Boundary;
}): boolean;
