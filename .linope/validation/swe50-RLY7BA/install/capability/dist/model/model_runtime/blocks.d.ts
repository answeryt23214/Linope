import { type JsonObject } from "../../types.js";
export type Block = {
    type: "text" | "reasoning";
    text: string;
} | {
    type: "tool-call";
    name: string;
    arguments: unknown;
    id: string;
    index: number;
} | {
    type: "tool-result";
    request_id: string;
    output: unknown;
    is_error: boolean;
};
export declare class TextBlock {
    text: string;
    readonly type: "text";
    constructor(text?: string);
}
export declare class ReasoningBlock {
    text: string;
    readonly type: "reasoning";
    constructor(text?: string);
}
export declare class ToolCallBlock {
    name: string;
    id: string;
    index: number;
    readonly type: "tool-call";
    arguments: unknown;
    constructor(name?: string, args?: unknown, id?: string, index?: number);
}
export declare class ToolResultBlock {
    request_id: string;
    output: unknown;
    is_error: boolean;
    readonly type: "tool-result";
    constructor(request_id?: string, output?: unknown, is_error?: boolean);
}
export declare class ModelTurn {
    blocks: Block[];
    finish_reason: string;
    usage?: Record<string, number> | undefined;
    constructor(blocks?: Block[], finish_reason?: string, usage?: Record<string, number> | undefined);
    text(): string;
    tool_calls(): ToolCallBlock[];
    to_payload(): JsonObject;
}
export declare function block_from_payload(raw: unknown): Block | null;
export declare function rpc_from_turn(turn: ModelTurn): JsonObject;
export declare function turn_from_payload(raw: unknown): ModelTurn | null;
