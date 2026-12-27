import { object } from "../../types.js";
import { ModelTurn, TextBlock, ReasoningBlock, ToolCallBlock, } from "./blocks.js";
export class BlockAssembler {
    text = "";
    reasoning = "";
    tools = new Map();
    finishReason = "stop";
    usage;
    errors = [];
    push(raw) {
        if (!raw || typeof raw !== "object")
            return;
        const part = object(raw);
        if (part.type === "text" || part.type === "text-delta")
            this.text += String(part.text ?? "");
        else if (part.type === "reasoning" || part.type === "reasoning-delta")
            this.reasoning += String(part.text ?? "");
        else if (part.type === "tool-call" || part.type === "tool-call-delta") {
            const index = Number(part.index ?? 0), previous = this.tools.get(index) ?? { name: "", id: "", arguments: "" };
            if (part.name)
                previous.name = part.name;
            if (part.id)
                previous.id = part.id;
            if (part.arguments !== undefined)
                previous.arguments =
                    typeof part.arguments === "string"
                        ? String(previous.arguments ?? "") + part.arguments
                        : part.arguments;
            this.tools.set(index, previous);
        }
        else if (part.type === "usage")
            this.usage = { ...this.usage, ...object(part.usage) };
        else if (part.type === "finish")
            this.finishReason = String(part.finish_reason ?? part.reason ?? "stop");
        else if (part.type === "error")
            this.errors.push(String(part.message ?? part.error ?? "model error"));
    }
    finish() {
        const blocks = [];
        if (this.text)
            blocks.push(new TextBlock(this.text));
        if (this.reasoning)
            blocks.push(new ReasoningBlock(this.reasoning));
        if (!["length", "max_tokens", "max-tokens", "incomplete"].includes(this.finishReason))
            for (const [index, call] of [...this.tools].sort(([a], [b]) => a - b)) {
                if (!call.name) {
                    this.errors.push(`tool call ${index} has no name`);
                    continue;
                }
                let args = call.arguments;
                try {
                    if (typeof args === "string")
                        args = JSON.parse(args || "{}");
                }
                catch {
                    this.errors.push(`Invalid tool arguments: ${call.name}`);
                    continue;
                }
                blocks.push(new ToolCallBlock(String(call.name), args, String(call.id), index));
            }
        if (this.errors.length)
            blocks.push(new TextBlock(this.errors.join("; ")));
        return new ModelTurn(blocks, this.finishReason, this.usage);
    }
}
export function assemble(parts) {
    const assembler = new BlockAssembler();
    parts.forEach((part) => assembler.push(part));
    return assembler.finish();
}
