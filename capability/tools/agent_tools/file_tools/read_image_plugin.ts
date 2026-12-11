import { dispatch } from "./files.js";
import { schemas } from "../../schema.js";
import { workspace_tool } from "../../profile.js";
import {
  object,
  type CapabilityContext,
  type JsonObject,
} from "../../../types.js";
export const tool_schemas = () => schemas("tools.read_image");
export async function load(
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
) {
  if (kind !== "tool") throw new Error(`Unsupported resource kind: ${kind}`);
  return dispatch("read_image", object(body), params, context);
}
export const capability_profile = (id: string, changes: unknown) =>
  workspace_tool(id, changes, "read-only");

export const PLUGIN_NAME = "read_image";

export const PLUGIN_VERSION = "1.0";
