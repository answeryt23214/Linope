import { loadShell, ShellService } from "./shell.js";
import { schemas } from "../../schema.js";
import type { CapabilityContext, JsonObject } from "../../../types.js";
export const tool_schemas = () => schemas("tools.bash_persistent");
export const create = (context: CapabilityContext) => {
  const service = new ShellService(context);
  return (kind: string, body: unknown, params: JsonObject = {}) =>
    loadShell("bash", kind, body, params, context, service, true);
};
export const load = (
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
) => create(context)(kind, body, params);

export const PLUGIN_NAME = "bash_persistent";

export const PLUGIN_VERSION = "1.0";
