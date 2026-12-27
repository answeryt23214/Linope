import { type CapabilityContext, type JsonObject } from "../../../types.js";
export declare const tool_schemas: () => import("../../../types.js").ToolSchema[];
export declare function load(kind: string, body: unknown, _params?: JsonObject, context?: CapabilityContext): Promise<string>;
export declare const PLUGIN_NAME = "terminal_close_session";
export declare const PLUGIN_VERSION = "1.0";
