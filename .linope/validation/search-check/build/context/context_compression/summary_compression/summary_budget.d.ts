import type { Message } from "../../types.js";
export declare function compute_summary_budget(messages: Message[], estimator: (m: Message[]) => number, o?: {
    minimum?: number;
    maximum?: number;
    ratio?: number;
}): number;
