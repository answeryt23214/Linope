import type { Message } from "../../types.js";
import type { GroundingOptions } from "./latest_task_grounding.js";
export declare function build_static_fallback(messages: Message[], o: GroundingOptions & {
    normalize_summary: (s: string) => string;
    previous_summary?: string | null;
    reason?: string | null;
    turn_max_chars?: number;
}): string;
