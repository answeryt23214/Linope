import type { JsonObject, ToolSchema } from "./types.js";
export interface LpDescriptor extends JsonObject {
    id: string;
    aliases?: string[];
    purpose?: string;
    module?: string;
    schemas?: ToolSchema[];
    resources?: unknown[];
    scheduling?: JsonObject;
    model?: JsonObject;
    desktop?: JsonObject;
    library?: boolean;
    process?: boolean;
}
export declare function readLpBuffer(buffer: Buffer, options?: {
    prompts?: boolean;
}): {
    descriptor: LpDescriptor;
    prompts: Record<string, string>;
    privateConfig: JsonObject;
};
export declare function bindPrivateConfig(value: JsonObject | undefined): void;
export declare function descriptor(id: string): LpDescriptor;
export declare function allDescriptors(): LpDescriptor[];
export declare function schemas(id: string): ToolSchema[];
export declare function toolPrompt(id: string): string;
export declare function systemPrompt(id: string): string;
export declare function privateConfig(id?: string): JsonObject;
