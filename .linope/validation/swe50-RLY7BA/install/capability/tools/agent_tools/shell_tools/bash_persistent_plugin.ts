import { createShell } from "./shell.js";
import { schemas } from "../../schema.js";
import type { CapabilityContext, JsonObject } from "../../../types.js";
export const tool_schemas = () => schemas("tools.bash_persistent");
export const create = (context: CapabilityContext) =>
  createShell("bash", context, true);
export const load = (
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
) => create(context)(kind, body, params);

export const PLUGIN_NAME = "bash_persistent";

export const PLUGIN_VERSION = "1.0";
