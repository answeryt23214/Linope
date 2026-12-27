import { loadSearch } from "./search.js";
import { schemas } from "../../schema.js";
import type { CapabilityContext, JsonObject } from "../../../types.js";
export const CARD = {
  provider: "keenable",
  endpoint: "https://api.keenable.ai/v1/search",
  api_key_env: "KEENABLE_API_KEY",
};
export const tool_schemas = () => schemas("tools.keenable");
export const load = (
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
) => loadSearch(CARD, kind, body, params, context);

export const PLUGIN_NAME = "keenable";

export const PLUGIN_VERSION = "1.0";
