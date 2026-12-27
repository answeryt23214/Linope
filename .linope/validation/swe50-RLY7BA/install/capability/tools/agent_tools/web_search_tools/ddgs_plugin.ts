import { loadSearch } from "./search.js";
import { schemas } from "../../schema.js";
import type { CapabilityContext, JsonObject } from "../../../types.js";
export const CARD = { provider: "ddgs", endpoint: "", api_key_env: "" };
export const tool_schemas = () => schemas("tools.ddgs");
export const load = (
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
) => loadSearch(CARD, kind, body, params, context);

export const PLUGIN_NAME = "ddgs";

export const PLUGIN_VERSION = "1.0";
