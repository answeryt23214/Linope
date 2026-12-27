import type { Message, Predicate } from "../../types.js";
export declare const NO_USER_TASK_SENTINEL = "None. This session contains no user-authored turns.", HISTORICAL_TASK_HEADING = "## Historical Task Snapshot";
export declare function transcript_has_real_user(messages: Message[], o: {
    is_synthetic_user: Predicate;
}): boolean;
export declare function validate_summary_provenance(summary: string, o: {
    has_user_turn: boolean;
}): void;
