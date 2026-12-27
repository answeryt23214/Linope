import { type CapabilityContext, type JsonObject } from "../../../types.js";
export type Interface = "openai_chat" | "openai_response" | "anthropic" | "gemini";
export declare function messages(value: unknown): JsonObject[];
export declare function request(kind: Interface, payload: JsonObject): {
    url: string;
    headers: Record<string, string>;
    body: JsonObject;
};
export declare function parts(kind: Interface, value: unknown): JsonObject[];
export declare function callProvider(kind: Interface, payload: JsonObject, context?: CapabilityContext): Promise<import("../../model_runtime/blocks.js").ModelTurn>;
