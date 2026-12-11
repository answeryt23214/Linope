import { loadShell, ShellService } from "./shell.js";
import { schemas } from "../../schema.js";
import type { CapabilityContext, JsonObject } from "../../../types.js";
export const tool_schemas = () => schemas("tools.pwsh");
export const create = (context: CapabilityContext) => {
  const service = new ShellService(context);
  return (kind: string, body: unknown, params: JsonObject = {}) =>
    loadShell("pwsh", kind, body, params, context, service, false);
};
export const load = (
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
) => create(context)(kind, body, params);

export const PLUGIN_NAME = "pwsh";

export const PLUGIN_VERSION = "1.0";
