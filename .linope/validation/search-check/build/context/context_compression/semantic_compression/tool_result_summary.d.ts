import type { Message } from "../../types.js";
import { type Selection, type Summary } from "./common.js";
export declare const default_tool_result_summary: Summary;
export declare function summarize_tool_results(messages: Message[], o: {
    should_summarize: Selection;
    summary_callback?: Summary;
}): Message[];
