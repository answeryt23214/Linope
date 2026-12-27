import { dispatch } from "./files.js";
import { schemas } from "../../schema.js";
import {
  object,
  type CapabilityContext,
  type JsonObject,
} from "../../../types.js";
export const tool_schemas = () => schemas("tools.str_replace_editor");
export async function load(
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
) {
  if (kind !== "tool") throw new Error(`Unsupported resource kind: ${kind}`);
  return dispatch("str_replace_editor", object(body), params, context);
}

export const PLUGIN_NAME = "str_replace_editor";

export const PLUGIN_VERSION = "1.0";
