import type { JsonObject } from "../../types.js";
export declare class TextBlock {
    text: string;
    readonly type = "text";
    readonly id: string;
    constructor(text: string);
}
export declare class ThinkingBlock {
    thinking: string;
    extra: JsonObject;
    readonly type = "thinking";
    readonly id: string;
    constructor(thinking: string, extra?: JsonObject);
}
export declare class HintBlock {
    hint: string | unknown[];
    source: string | null;
    readonly type = "hint";
    readonly id: string;
    constructor(hint: string | unknown[], source?: string | null);
}
export declare class Base64Source {
    data: string;
    media_type: string;
    readonly type = "base64";
    constructor(data: string, media_type: string);
}
export declare class URLSource {
    url: string;
    media_type: string;
    readonly type = "url";
    constructor(url: string, media_type: string);
}
export declare class DataBlock {
    source: Base64Source | URLSource;
    name: string | null;
    readonly type = "data";
    readonly id: string;
    constructor(source: Base64Source | URLSource, name?: string | null);
}
export declare enum ToolCallState {
    PENDING = "pending",
    ASKING = "asking",
    ALLOWED = "allowed",
    SUBMITTED = "submitted",
    FINISHED = "finished"
}
export declare enum ToolResultState {
    SUCCESS = "success",
    ERROR = "error",
    INTERRUPTED = "interrupted",
    DENIED = "denied",
    RUNNING = "running"
}
export declare class ToolCallBlock {
    id: string;
    name: string;
    input: string;
    state: ToolCallState;
    suggested_rules: unknown[];
    readonly type = "tool_call";
    constructor(id: string, name: string, input: string, state?: ToolCallState, suggested_rules?: unknown[]);
}
export declare class ToolResultBlock {
    id: string;
    name: string;
    output: string | unknown[];
    state: ToolResultState;
    metadata: JsonObject;
    readonly type = "tool_result";
    constructor(id: string, name: string, output: string | unknown[], state?: ToolResultState, metadata?: JsonObject);
}
