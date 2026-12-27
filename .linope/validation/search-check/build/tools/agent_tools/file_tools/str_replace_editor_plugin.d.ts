import { type CapabilityContext, type JsonObject } from "../../../types.js";
export declare const tool_schemas: () => import("../../../types.js").ToolSchema[];
export declare function load(kind: string, body: unknown, params?: JsonObject, context?: CapabilityContext): Promise<string>;
export declare const capability_profile: (id: string, changes: unknown) => import("../../../types.js").ProcessDeclaration;
export declare const PLUGIN_NAME = "str_replace_editor";
export declare const PLUGIN_VERSION = "1.0";
