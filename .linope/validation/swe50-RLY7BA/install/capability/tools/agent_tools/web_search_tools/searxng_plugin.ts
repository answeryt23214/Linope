import { loadSearch } from "./search.js";
import { schemas } from "../../schema.js";
import type { CapabilityContext, JsonObject } from "../../../types.js";
export const CARD = {
  provider: "searxng",
  endpoint: "",
  api_key_env: "SEARXNG_URL",
};
export const tool_schemas = () => schemas("tools.searxng");
export const load = (
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
) => loadSearch(CARD, kind, body, params, context);

export const PLUGIN_NAME = "searxng";

export const PLUGIN_VERSION = "1.0";
