import { type CapabilityContext, type ToolSchema, type JsonObject } from "../types.js";
/** Preserve the memory reader's order, roles, tool links and multimodal content. */
export declare function compose_context(question: unknown, page?: unknown, committedOnly?: boolean): JsonObject[];
export interface CatalogEntry {
    id: string;
    purpose: string;
    pid?: number | null;
    ready?: boolean;
    disabled?: boolean;
}
type ModelInput = {
    messages: JsonObject[];
    tools: ToolSchema[];
};
export declare function load(kind: string, body: unknown, params: JsonObject & {
    with_model: true;
}, context?: CapabilityContext): Promise<ModelInput>;
export declare function load(kind: string, body: unknown, params?: JsonObject, context?: CapabilityContext): Promise<JsonObject[]>;
export {};
