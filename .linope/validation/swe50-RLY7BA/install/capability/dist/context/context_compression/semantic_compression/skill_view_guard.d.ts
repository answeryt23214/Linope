import type { Message } from "../../types.js";
export declare const DEFAULT_MARKER_PREFIX = "[SKILL_PRUNED:";
export declare function skill_view_sites(messages: Message[]): [number, string, string][];
export declare function protected_skill_names(messages: Message[], o: {
    protected_start: number;
    recent_messages?: number;
}): Set<string>;
export declare function collect_ghost_skill_markers(messages: Message[], o: {
    marker_factory: (name: string) => string;
    raw_result_min_chars?: number;
    marker_prefix?: string;
    max_markers?: number;
}): string[];
export declare function build_skill_protection_callback(messages: Message[], o: {
    protected_start: number;
    recent_messages?: number;
}): (_index: number, name: string, args: string, _message: Message) => boolean;
