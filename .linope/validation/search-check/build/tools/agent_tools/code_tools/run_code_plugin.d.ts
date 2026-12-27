import { type CapabilityContext, type JsonObject } from "../../../types.js";
export declare const tool_schemas: () => import("../../../types.js").ToolSchema[];
export declare function run_code(body: JsonObject, context?: CapabilityContext): Promise<string>;
export declare function load(kind: string, body: unknown, _params?: JsonObject, context?: CapabilityContext): Promise<string>;
export declare const PLUGIN_NAME = "run_code";
export declare const PLUGIN_VERSION = "1.0";
