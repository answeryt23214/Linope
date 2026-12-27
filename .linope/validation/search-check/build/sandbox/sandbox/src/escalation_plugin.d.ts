import { type JsonObject } from "../../../types.js";
export declare const WIDER_MODES: Record<string, string[]>, ESCALATION_TARGETS: string[];
export declare const ALLOWED_ONCE = "allowed-once", REJECTED = "rejected", CANCELLED = "cancelled", UNAVAILABLE = "unavailable";
export declare function validate_escalation_args(permissions?: string | null, justification?: string | null): void;
export declare const sandbox_denial_marker: (mode: string) => string;
export declare const escalation_hint_marker: (subject: string) => string;
export declare function approve_escalation(request: JsonObject, approval: {
    approver?: (payload: JsonObject) => string | Promise<string>;
    agent?: unknown;
    tool_name?: string;
    call_id?: string;
    signal?: AbortSignal;
}): Promise<string>;
export declare const PLUGIN_NAME = "sandbox_escalation";
export declare const PLUGIN_VERSION = "1.0";
