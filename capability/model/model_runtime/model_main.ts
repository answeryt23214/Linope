import { rpc_from_turn } from "./blocks.js";
import { call_model } from "./call_model.js";
import {
  object,
  type CapabilityContext,
  type JsonObject,
} from "../../types.js";

export function message_request(body: unknown): {
  messages: unknown[];
  tools?: unknown;
  tool_choice?: unknown;
} {
  if (typeof body === "string")
    return { messages: [{ role: "user", content: body }] };
  if (Array.isArray(body)) return { messages: body };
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
export async function load_named_card(
  card: string,
  kind: string,
  body: unknown,
  callParams: JsonObject = {},
  context: CapabilityContext = {},
) {
  if (kind !== "model" && kind !== "message")
    throw new Error(`Unsupported model resource kind: ${kind}`);
  const turn = await call_model(
    card,
    { ...callParams, ...message_request(body) },
    context,
  );
  return { ...turn.to_payload(), rpc: rpc_from_turn(turn) };
}
