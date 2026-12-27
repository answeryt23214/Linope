import { type JsonObject } from "../../../types.js";
export declare const MODE_EVENT = "sandbox/mode";
export declare function require_sandbox_mode(mode: string): string;
export declare function effective_sandbox_mode(events: JsonObject[]): string | null;
export declare function set_sandbox_mode(session: {
    append?: (type: string, data: JsonObject) => void;
    events?: JsonObject[];
}, mode: string): void;
export declare function validate_mode_event(event: JsonObject): void;
export declare const PLUGIN_NAME = "sandbox_session_mode";
export declare const PLUGIN_VERSION = "1.0";
