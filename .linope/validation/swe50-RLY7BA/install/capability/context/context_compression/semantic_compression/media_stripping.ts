import type { Message } from "../../types.js";
import { row, type Selection } from "./common.js";
export const IMAGE_TYPES = new Set(["image", "image_url", "input_image"]);
interface Options {
  placeholder?: string;
  stale_sidecar_keys?: string[];
}
export function replace_image_parts(
  messages: Message[],
  options: Options & { should_replace: Selection },
): Message[] {
  let changed = false;
  const result = messages.map((m, i) => {
    if (
      !Array.isArray(m.content) ||
      !options.should_replace(i, m) ||
      !m.content.some((p) => IMAGE_TYPES.has(String(row(p).type)))
    )
      return m;
    const replacement: Message = {
      ...m,
      content: m.content.map((p) =>
        IMAGE_TYPES.has(String(row(p).type))
          ? {
              type: "text",
              text:
                options.placeholder ??
                "[Attached image — stripped after compression]",
            }
          : p,
      ),
    };
    for (const key of options.stale_sidecar_keys ?? ["api_content"])
      delete replacement[key];
    changed = true;
    return replacement;
  });
  return changed ? result : messages;
}
export function strip_historical_media(
  messages: Message[],
  options: Options = {},
): Message[] {
  let anchor = -1;
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (
      m.role === "user" &&
      Array.isArray(m.content) &&
      m.content.some((p) => IMAGE_TYPES.has(String(row(p).type)))
    ) {
      anchor = i;
      break;
    }
  }
  return anchor <= 0
    ? messages
    : replace_image_parts(messages, {
        ...options,
        should_replace: (i) => i < anchor,
      });
}
