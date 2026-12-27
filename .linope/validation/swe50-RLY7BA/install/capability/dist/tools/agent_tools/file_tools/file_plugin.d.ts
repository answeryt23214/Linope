import { type CapabilityContext, type JsonObject } from "../../../types.js";
export declare function normalize_read_pagination(offset?: number, limit?: number): [number, number];
export declare function normalize_search_pagination(offset?: number, limit?: number): [number, number];
export declare function redact_sensitive_text(text: string): string;
export declare function truncate_to_char_budget(content: string, max_chars: number): [string, number, boolean];
/** Per-caller read cache and serialized edits replace task-id globals. */
export declare class FileTools {
    readonly context: CapabilityContext;
    readonly params: JsonObject;
    private stamps;
    private cache;
    constructor(context: CapabilityContext, params?: JsonObject, stamps?: Map<string, number>, cache?: Map<string, {
        mtime: number;
        hits: number;
    }>);
    read_file_tool(args: JsonObject): Promise<JsonObject>;
    write_file_tool(args: JsonObject): Promise<JsonObject>;
    patch_tool(args: JsonObject): Promise<JsonObject>;
    private stale;
    private invalidate;
    search_tool(args: JsonObject): Promise<JsonObject>;
    load(kind: string, body: unknown, params?: JsonObject, context?: CapabilityContext): Promise<string>;
}
export declare const create: (context: CapabilityContext, params?: JsonObject) => FileTools;
export declare const load: (kind: string, body: unknown, params?: JsonObject, context?: CapabilityContext) => Promise<string>;
export declare const PLUGIN_NAME = "file_ops";
export declare const PLUGIN_VERSION = "1.0";
