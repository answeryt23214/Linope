import { type CapabilityContext, type JsonObject } from "../../../types.js";
export declare function write(args: JsonObject, _params: JsonObject, context: CapabilityContext): Promise<string>;
export declare function str_replace_editor(args: JsonObject, _params: JsonObject, context: CapabilityContext): Promise<string>;
export declare function read_image(args: JsonObject, _params: JsonObject, context: CapabilityContext): Promise<string>;
export declare function read(args: JsonObject, _params: JsonObject, context: CapabilityContext): Promise<string>;
export declare const edit: (args: JsonObject, _params: JsonObject, context: CapabilityContext) => Promise<string>;
export declare const apply_patch: (args: JsonObject, _params: JsonObject, context: CapabilityContext) => Promise<string>;
export declare function find(args: JsonObject, _params: JsonObject, context: CapabilityContext): Promise<string>;
export declare function search(args: JsonObject, context: CapabilityContext): Promise<{
    text: string;
    matches: import("@deepseek-ai/dsh-tool-fs-search").GrepMatch[];
    limit: number;
}>;
export declare function grep(args: JsonObject, _params: JsonObject, context: CapabilityContext): Promise<string>;
