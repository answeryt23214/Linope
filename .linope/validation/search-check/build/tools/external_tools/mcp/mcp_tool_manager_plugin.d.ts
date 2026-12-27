import { type JsonObject, type CapabilityContext, type ToolSchema } from "../../../types.js";
export declare function hub_url(): Promise<string>;
export declare function discover_tools(params?: JsonObject, context?: CapabilityContext): Promise<ToolSchema[]>;
export declare function content_text(result: JsonObject): string;
export declare function load(kind: string, body: unknown, params?: JsonObject, context?: CapabilityContext): Promise<string>;
export declare const PLUGIN_NAME = "mcp_tool_manager";
export declare const PLUGIN_VERSION = "1.0";
