import type { Message } from "../../types.js";
import type { GroundingOptions } from "./latest_task_grounding.js";
export declare function derive_auto_focus(messages: Message[], o: GroundingOptions & {
    max_turns?: number;
    turn_max_chars?: number;
}): string | null;
