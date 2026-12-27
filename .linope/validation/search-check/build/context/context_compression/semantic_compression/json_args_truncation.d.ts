import type { Message } from "../../types.js";
import { type Selection } from "./common.js";
export declare function truncate_tool_call_arguments(messages: Message[], options?: {
    should_truncate?: Selection;
    trigger_chars?: number;
    leaf_chars?: number;
    suffix?: string;
}): Message[];
