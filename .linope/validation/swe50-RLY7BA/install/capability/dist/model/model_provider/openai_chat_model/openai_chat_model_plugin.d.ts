import type { CapabilityContext, JsonObject } from "../../../types.js";
export declare function load(kind: string, body: unknown, callParams?: JsonObject, context?: CapabilityContext): Promise<{
    rpc: JsonObject;
}>;
export declare function capability_profile(id: string, changes?: readonly (readonly [string, string])[]): Promise<import("../card_profile.js").ModelConfiguration>;
