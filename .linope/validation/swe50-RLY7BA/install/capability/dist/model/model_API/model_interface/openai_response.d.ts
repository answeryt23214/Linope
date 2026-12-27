import type { CapabilityContext, JsonObject } from "../../../types.js";
export declare const call_api: (payload: JsonObject, context?: CapabilityContext) => Promise<import("../../model_runtime/blocks.js").ModelTurn>;
export declare const build_request: (payload: JsonObject) => {
    url: string;
    headers: Record<string, string>;
    body: JsonObject;
};
export declare const parse_stream_parts: (value: unknown) => JsonObject[];
export declare const parse_response_turn: (value: unknown) => JsonObject;
export declare const parse_response: (value: unknown) => string;
