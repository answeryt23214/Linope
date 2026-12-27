import type { Message } from "../../types.js";
export declare function run_deterministic_pipeline(messages: Message[], options: {
    passes: Iterable<(messages: Message[]) => Message[]>;
}): Message[];
