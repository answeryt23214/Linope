import type { JsonObject } from "../../../../types.js";
export const DEFAULT_IMAGE_TOKEN_COST = 1500;
export function estimate_text_tokens_rough(text: string): number {
  const chars = [...String(text || "")];
  const dense = chars.filter((c) =>
    /[\u1100-\u11ff\u2e80-\u9fff\ua960-\ua97f\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]/u.test(
      c,
    ),
  ).length;
  return dense + Math.ceil((chars.length - dense) / 4);
}
const row = (x: unknown): JsonObject =>
  x && typeof x === "object" && !Array.isArray(x) ? (x as JsonObject) : {};
export function estimate_image_tokens(
  message: JsonObject,
  cost = DEFAULT_IMAGE_TOKEN_COST,
): number {
  const content = message.content;
  const parts = [
    ...(Array.isArray(content) ? content : []),
    ...(Array.isArray(message._anthropic_content_blocks)
      ? message._anthropic_content_blocks
      : []),
    ...(row(content)._multimodal && Array.isArray(row(content).content)
      ? (row(content).content as unknown[])
      : []),
  ];
  return (
    parts.filter((p) =>
      ["image", "image_url", "input_image"].includes(String(row(p).type)),
    ).length * cost
  );
}
export function estimate_message_tokens_rough(
  message: JsonObject,
  estimate = estimate_text_tokens_rough,
): number {
  const shadow = { ...message };
  delete shadow._anthropic_content_blocks;
  if (Array.isArray(shadow.content))
    shadow.content = shadow.content.map((p) =>
      ["image", "image_url", "input_image"].includes(String(row(p).type))
        ? { type: row(p).type, image: "[stripped]" }
        : p,
    );
  else if (row(shadow.content)._multimodal)
    shadow.content = row(shadow.content).text_summary || "";
  return estimate(JSON.stringify(shadow));
}
export function estimate_messages_tokens_rough(
  messages: JsonObject[],
  text = estimate_text_tokens_rough,
  image = estimate_image_tokens,
): number {
  return (messages || []).reduce(
    (sum, m) => sum + estimate_message_tokens_rough(m, text) + image(m),
    0,
  );
}
export function estimate_tool_tokens_rough(tools: JsonObject[]): number {
  return Math.ceil(
    (tools || []).reduce((sum, t) => {
      const f = row(t.function);
      const v = Object.keys(f).length ? f : t;
      return (
        sum +
        String(v.name || "").length +
        String(v.description || "").length +
        JSON.stringify(v.parameters || {}).length
      );
    }, 0) / 4,
  );
}
