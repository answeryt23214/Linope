import type { Message } from "../../types.js";
interface Options {
    classify_content: (v: unknown) => string | null;
    strip_summary: (s: string) => string;
    content_text: (v: unknown) => string;
}
export declare function find_handoffs(messages: Message[], start: number, end: number, o: Options): [number, string][];
export declare function strip_handoff_message(message: Message, o: Pick<Options, "classify_content">): Message | null;
export declare function rehydrate_handoffs(messages: Message[], o: Options & {
    start: number;
    end: number;
    real_user_present: boolean;
}): {
    hits: [number, string][];
    indices: Set<number>;
    previous_summary: string | null;
    has_user_turn: boolean;
};
export {};
