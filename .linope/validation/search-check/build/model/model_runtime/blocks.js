import { object } from "../../types.js";
export class TextBlock {
    text;
    type = "text";
    constructor(text = "") {
        this.text = text;
    }
}
export class ReasoningBlock {
    text;
    type = "reasoning";
    constructor(text = "") {
        this.text = text;
    }
}
export class ToolCallBlock {
    name;
    id;
    index;
    type = "tool-call";
    arguments;
    constructor(name = "", args = null, id = "", index = 0) {
        this.name = name;
        this.id = id;
        this.index = index;
        this.arguments = args;
    }
}
export class ToolResultBlock {
    request_id;
    output;
    is_error;
    type = "tool-result";
    constructor(request_id = "", output = null, is_error = false) {
        this.request_id = request_id;
        this.output = output;
        this.is_error = is_error;
    }
}
export class ModelTurn {
    blocks;
    finish_reason;
    usage;
    constructor(blocks = [], finish_reason = "stop", usage) {
        this.blocks = blocks;
        this.finish_reason = finish_reason;
        this.usage = usage;
    }
    text() {
        return this.blocks
            .filter((block) => block.type === "text")
            .map((block) => block.text)
            .filter(Boolean)
            .join("\n");
    }
    tool_calls() {
        return this.blocks.filter((block) => block.type === "tool-call");
    }
    to_payload() {
        return {
            type: "model_turn",
            blocks: this.blocks,
            finish_reason: this.finish_reason,
            ...(this.usage ? { usage: this.usage } : {}),
        };
    }
}
export function block_from_payload(raw) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw))
        return null;
    const row = object(raw);
    switch (row.type) {
        case "text":
            return new TextBlock(String(row.text ?? ""));
        case "reasoning":
            return new ReasoningBlock(String(row.text ?? ""));
        case "tool-call":
            return new ToolCallBlock(String(row.name ?? ""), row.arguments, String(row.id ?? ""), Number(row.index ?? 0));
        case "tool-result":
            return new ToolResultBlock(String(row.request_id ?? ""), row.output, Boolean(row.is_error));
        default:
            return null;
    }
}
export function rpc_from_turn(turn) {
    const calls = turn.tool_calls();
    if (!calls.length) {
        return {
            jsonrpc: "2.0",
            result: { role: "assistant", content: turn.text() },
        };
    }
    return {
        jsonrpc: "2.0",
        method: "resource.operate",
        params: {
            calls: calls.map((call) => ({
                tool_call_id: call.id,
                method: "resource.operate",
                params: {
                    capability: call.name,
                    operation: "call",
                    arguments: call.arguments,
                    tool_call_id: call.id,
                },
            })),
        },
    };
}
export function turn_from_payload(raw) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw))
        return null;
    const row = object(raw);
    if (row.type !== "model_turn")
        return null;
    return new ModelTurn((Array.isArray(row.blocks) ? row.blocks : [])
        .map(block_from_payload)
        .filter((b) => b !== null), String(row.finish_reason ?? "stop"), row.usage);
}
