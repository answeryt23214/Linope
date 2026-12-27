import { loadSearch } from "./search.js";
import { schemas } from "../../schema.js";
import type { CapabilityContext, JsonObject } from "../../../types.js";
export const CARD = {
  provider: "brave_free",
  endpoint: "https://api.search.brave.com/res/v1/web/search",
  api_key_env: "BRAVE_SEARCH_API_KEY",
};
export const tool_schemas = () => schemas("tools.brave_free");
export const load = (
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
) => loadSearch(CARD, kind, body, params, context);

export const PLUGIN_NAME = "brave_free";

export const PLUGIN_VERSION = "1.0";
