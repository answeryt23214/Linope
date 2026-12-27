import type { Message, Predicate } from "../../types.js";
export declare const HEADING = "## Historical Task Snapshot";
export interface GroundingOptions {
    is_real_user: Predicate;
    content_text: (v: unknown) => string;
    redactor: (s: string) => string;
    max_chars?: number;
}
export declare function latest_task_snapshot(messages: Message[], o: GroundingOptions): string | null;
export declare function ground_latest_task(summary: string, messages: Message[], o: GroundingOptions): string;
