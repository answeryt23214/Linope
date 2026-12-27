import type { Message } from "../../types.js";
import { row, calls } from "../semantic_compression/common.js";
export function serialize_turns(
  messages: Message[],
  o: {
    redactor: (s: string) => string;
    think_stripper: (s: string) => string;
    image_labeler: (part: Message) => string;
    content_max_chars?: number;
    content_head_chars?: number;
    content_tail_chars?: number;
    tool_args_max_chars?: number;
    tool_args_head_chars?: number;
  },
): string {
  const maximum = o.content_max_chars ?? 6000,
    head = o.content_head_chars ?? 4000,
    tail = o.content_tail_chars ?? 1500,
    argsMaximum = o.tool_args_max_chars ?? 1500,
    argsHead = o.tool_args_head_chars ?? 1200;
  if (Math.min(maximum, head, tail, argsMaximum, argsHead) < 0)
    throw new Error("serialization limits must be non-negative");
  const truncate = (text: string, max: number, head: number, tail = 0) =>
    text.length <= max
      ? text
      : tail
        ? text.slice(0, head) + "\n...[truncated]...\n" + text.slice(-tail)
        : text.slice(0, head) + "...";
  const contentText = (v: unknown): string =>
    typeof v === "string"
      ? v
      : !Array.isArray(v)
        ? v == null
          ? ""
          : String(v)
        : v
            .flatMap((p) =>
              typeof p === "string"
                ? [p]
                : p && typeof p === "object"
                  ? ["text", "input_text"].includes(String(p.type))
                    ? [String(p.text || "")]
                    : ["image", "image_url", "input_image"].includes(
                          String(p.type),
                        )
                      ? [o.image_labeler(p)]
                      : [`[${p.type || "attachment"}]`]
                  : [],
            )
            .join("\n");
  return messages
    .map((m) => {
      const role = String(m.role || "unknown");
      let content = o.redactor(contentText(m.content));
      if (role === "assistant") content = o.think_stripper(content);
      content = truncate(content, maximum, head, tail);
      if (role === "tool")
        return `[TOOL RESULT ${m.tool_call_id || ""}]: ${content}`;
      if (role === "assistant") {
        const callText = calls(m).map((call) => {
          const f = row(row(call).function);
          return `  ${f.name || "?"}(${truncate(o.redactor(String(f.arguments || "")), argsMaximum, argsHead)})`;
        });
        if (callText.length)
          content += "\n[Tool calls:\n" + callText.join("\n") + "\n]";
      }
      return `[${role.toUpperCase()}]: ${content}`;
    })
    .join("\n\n");
}
