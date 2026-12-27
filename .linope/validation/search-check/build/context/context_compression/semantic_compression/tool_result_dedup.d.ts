import type { Message } from "../../types.js";
export declare const DUPLICATE_MARKER = "[Duplicate tool output \u2014 same content as a more recent call]";
export declare function deduplicate_tool_results(messages: Message[], options?: {
    min_chars?: number;
    marker?: string;
}): Message[];
