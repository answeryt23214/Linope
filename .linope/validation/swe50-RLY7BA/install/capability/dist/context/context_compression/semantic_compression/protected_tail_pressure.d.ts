import type { Message } from "../../types.js";
import { type Summary } from "./common.js";
export declare function demote_protected_tail_under_pressure(messages: Message[], o: {
    protected_start: number;
    soft_token_limit: number;
    estimate_messages: (m: Message[]) => number;
    summary_callback: Summary;
    keep_recent?: number;
    truncate_args_callback?: (m: Message[]) => Message[];
}): Message[];
