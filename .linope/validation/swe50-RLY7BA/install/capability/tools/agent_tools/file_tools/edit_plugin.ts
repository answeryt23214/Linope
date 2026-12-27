import { dispatch } from "./files.js";
import { schemas } from "../../schema.js";
import {
  object,
  type CapabilityContext,
  type JsonObject,
} from "../../../types.js";
export const tool_schemas = () => schemas("tools.edit");
export async function load(
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
) {
  if (kind !== "tool") throw new Error(`Unsupported resource kind: ${kind}`);
  const row = object(body);
  const name = row.name ?? "edit";
  if (name !== "edit" && name !== "apply_patch")
    throw new Error("Unknown edit operation");
  return dispatch(name, object(row.arguments ?? row), params, context);
}

export const PLUGIN_NAME = "edit";

export const PLUGIN_VERSION = "1.0";
