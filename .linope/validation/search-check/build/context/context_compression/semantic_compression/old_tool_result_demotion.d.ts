import type { Message } from "../../types.js";
import { type Selection, type Summary } from "./common.js";
export declare function demote_old_tool_results(messages: Message[], o: {
    should_demote: Selection;
    summary_callback: Summary;
    image_part_callback?: (parts: unknown[]) => unknown[] | null;
    protect_callback?: (index: number, name: string, args: string, message: Message) => boolean;
}): Message[];
