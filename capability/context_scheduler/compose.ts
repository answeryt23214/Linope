import type { JsonObject } from "../types.js";
export function model_body(
  system: string,
  question: string,
  rows: JsonObject[] = [],
): { messages: JsonObject[] } {
  const messages: JsonObject[] = [];
  if (system) messages.push({ role: "system", content: system });
  for (const item of rows) {
    if (item.real === "system" || item.kind === "system") continue;
    const content = String(item.content || "");
    if (!content || content === question) continue;
    const kind = String(item.kind || "user");
    messages.push({
      role: ["user", "model", "tool"].includes(kind) ? kind : "user",
      content,
    });
  }
  messages.push({ role: "user", content: question });
  return { messages };
}
