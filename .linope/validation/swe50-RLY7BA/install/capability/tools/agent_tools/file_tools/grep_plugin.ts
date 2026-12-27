import { search } from "./harness.js";
import { schemas } from "../../schema.js";
import {
  object,
  failure,
  type CapabilityContext,
  type JsonObject,
} from "../../../types.js";
export const tool_schemas = () => schemas("tools.grep");
export async function load(
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
) {
  if (kind !== "tool") throw new Error(`Unsupported resource kind: ${kind}`);
  try {
    return (await search(object(body), context)).text;
  } catch (error) {
    return failure(error);
  }
}

export const PLUGIN_NAME = "grep";

export const PLUGIN_VERSION = "1.0";
