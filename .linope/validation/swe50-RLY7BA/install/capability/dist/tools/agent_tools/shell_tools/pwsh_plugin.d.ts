import { type CapabilityContext, type JsonObject } from "../../../types.js";
export declare const tool_schemas: () => import("../../../types.js").ToolSchema[];
export declare function load(kind: string, body: unknown, params?: JsonObject, context?: CapabilityContext): Promise<string>;
export declare const create: (context: CapabilityContext) => (kind: string, body: unknown, params?: JsonObject, request?: CapabilityContext) => Promise<string>;
export declare const PLUGIN_NAME = "pwsh";
export declare const PLUGIN_VERSION = "1.0";
