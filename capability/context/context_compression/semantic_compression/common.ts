import type { Message } from "../../types.js";
import type { JsonObject } from "../../../types.js";
export const row = (value: unknown): JsonObject =>
  value && typeof value === "object" && !Array.isArray(value)
    ? (value as JsonObject)
    : {};
export const calls = (message: Message): unknown[] =>
  Array.isArray(message.tool_calls) ? message.tool_calls : [];
export const callId = (value: unknown) =>
  String(row(value).call_id || row(value).id || "");
export function callMap(messages: Message[]): Map<string, [string, string]> {
  const result = new Map<string, [string, string]>();
  for (const message of messages)
    for (const c of calls(message)) {
      const fn = row(row(c).function),
        id = callId(c);
      if (id)
        result.set(id, [
          String(fn.name || "unknown"),
          String(fn.arguments || ""),
        ]);
    }
  return result;
}
export type Selection = (index: number, message: Message) => boolean;
export type Summary = (name: string, args: string, content: string) => string;
