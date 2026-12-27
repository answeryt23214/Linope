import { rpc_from_turn } from "./blocks.js";
import { call_model } from "./call_model.js";
import { object, } from "../../types.js";
export function message_request(body) {
    if (typeof body === "string")
        return { messages: [{ role: "user", content: body }] };
    if (Array.isArray(body))
        return { messages: body };
    const row = object(body);
    if (!Array.isArray(row.messages))
        throw new TypeError("prompt content must be text or messages");
    return {
        messages: row.messages,
        ...(row.tools && row.tools !== "UNSET" ? { tools: row.tools } : {}),
        ...(row.tool_choice && row.tool_choice !== "UNSET"
            ? { tool_choice: row.tool_choice }
            : {}),
    };
}
export async function load_named_card(card, kind, body, callParams = {}, context = {}) {
    if (kind !== "model" && kind !== "message")
        throw new Error(`Unsupported model resource kind: ${kind}`);
    const turn = await call_model(card, { ...callParams, ...message_request(body) }, context);
    return { ...turn.to_payload(), rpc: rpc_from_turn(turn) };
}
