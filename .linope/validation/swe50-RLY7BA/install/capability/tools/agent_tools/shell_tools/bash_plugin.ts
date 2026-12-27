import { createShell } from "./shell.js";
import { schemas } from "../../schema.js";
import type { CapabilityContext, JsonObject } from "../../../types.js";
export const tool_schemas = () => schemas("tools.bash");
export const create = (context: CapabilityContext) =>
  createShell("bash", context);
export const load = (
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
) => create(context)(kind, body, params);
