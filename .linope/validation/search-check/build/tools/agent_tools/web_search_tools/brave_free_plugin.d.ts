import type { CapabilityContext, JsonObject } from "../../../types.js";
export declare const CARD: {
    provider: string;
    endpoint: string;
    api_key_env: string;
};
export declare const tool_schemas: () => import("../../../types.js").ToolSchema[];
export declare const load: (kind: string, body: unknown, params?: JsonObject, context?: CapabilityContext) => Promise<string>;
export declare const PLUGIN_NAME = "brave_free";
export declare const PLUGIN_VERSION = "1.0";
