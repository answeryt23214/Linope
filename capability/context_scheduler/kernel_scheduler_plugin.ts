import { clamp_selector } from "./kernel_scheduler.js";
import { object, type JsonObject } from "../types.js";
import { schemas } from "../tools/schema.js";
export const tool_schemas = () => schemas("context_scheduler.kernel_scheduler");
export function shorten(args: JsonObject): string {
  if (
    typeof args.question_address !== "string" ||
    !args.question_address.trim()
  )
    return "question_address is required";
  if (args.selector != null && typeof args.selector !== "string")
    return "selector must be a string";
  try {
    const [kept, notice] = clamp_selector(
      args.question_address,
      String(args.selector || ""),
    );
    return notice ? notice + "\n" + kept : kept;
  } catch (error) {
    return error instanceof Error ? error.message : String(error);
  }
}
export async function load(kind: string, body: unknown) {
  if (kind !== "tool") throw new Error(`Unsupported resource kind: ${kind}`);
  return shorten(object(body));
}
