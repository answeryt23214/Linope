import { loadSearch } from "./search.js";
import { schemas } from "../../schema.js";
import type { CapabilityContext, JsonObject } from "../../../types.js";
export const CARD = {
  provider: "tavily",
  endpoint: "https://api.tavily.com/search",
  api_key_env: "TAVILY_API_KEY",
};
export const tool_schemas = () => schemas("tools.tavily");
export const load = (
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
) => loadSearch(CARD, kind, body, params, context);

export const PLUGIN_NAME = "tavily";

export const PLUGIN_VERSION = "1.0";
