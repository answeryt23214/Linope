import {
  DependencyUnavailable,
  object,
  failure,
  ok,
  type CapabilityContext,
  type JsonObject,
} from "../../../types.js";
import { schemas } from "../../schema.js";
export const tool_schemas = () => schemas("tools.terminal_close_session");
export async function load(
  kind: string,
  body: unknown,
  _params: JsonObject = {},
  context: CapabilityContext = {},
) {
  if (kind !== "tool") throw new Error(`Unsupported resource kind: ${kind}`);
  try {
    if (!context.terminal) throw new DependencyUnavailable("terminal.call");
    return ok(
      await context.terminal.call(
        "terminal_close_session",
        object(body),
        context.signal,
      ),
    );
  } catch (error) {
    return failure(error);
  }
}

export const PLUGIN_NAME = "terminal_close_session";

export const PLUGIN_VERSION = "1.0";
