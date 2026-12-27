import { type CapabilityContext, type JsonObject } from "../../types.js";
export declare function message_request(body: unknown): {
    messages: unknown[];
    tools?: unknown;
    tool_choice?: unknown;
};
export declare function load_named_card(card: string, kind: string, body: unknown, callParams?: JsonObject, context?: CapabilityContext): Promise<{
    rpc: JsonObject;
}>;
