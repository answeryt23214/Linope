import type { Message } from "../../types.js";
import { row, calls, type Selection } from "./common.js";
export function truncate_tool_call_arguments(
  messages: Message[],
  options: {
    should_truncate?: Selection;
    trigger_chars?: number;
    leaf_chars?: number;
    suffix?: string;
  } = {},
): Message[] {
  const {
    should_truncate,
    trigger_chars = 500,
    leaf_chars = 200,
    suffix = "...[truncated]",
  } = options;
  const shrink = (value: unknown): unknown =>
    typeof value === "string"
      ? value.length > leaf_chars
        ? value.slice(0, leaf_chars) + suffix
        : value
      : Array.isArray(value)
        ? value.map(shrink)
        : value && typeof value === "object"
          ? Object.fromEntries(
              Object.entries(value).map(([k, v]) => [k, shrink(v)]),
            )
          : value;
  let changed = false;
  const result = messages.map((message, index) => {
    if (
      message.role !== "assistant" ||
      (should_truncate && !should_truncate(index, message))
    )
      return message;
    let modified = false;
    const tool_calls = calls(message).map((call) => {
      const fn = row(row(call).function),
        args = fn.arguments;
      if (typeof args !== "string" || args.length <= trigger_chars) return call;
      let parsed: unknown;
      try {
        parsed = JSON.parse(args);
      } catch {
        return call;
      }
      const replacement = JSON.stringify(shrink(parsed));
      if (replacement === args) return call;
      modified = true;
      return { ...row(call), function: { ...fn, arguments: replacement } };
    });
    if (!modified) return message;
    changed = true;
    return { ...message, tool_calls };
  });
  return changed ? result : messages;
}
