import { loadSearch } from "./search.js";
import { schemas } from "../../schema.js";
import type { CapabilityContext, JsonObject } from "../../../types.js";
export const CARD = {
  provider: "parallel",
  endpoint: "https://api.parallel.ai/v1beta/search",
  api_key_env: "PARALLEL_API_KEY",
};
export const tool_schemas = () => schemas("tools.parallel");
export const load = (
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
) => loadSearch(CARD, kind, body, params, context);

export const PLUGIN_NAME = "parallel";

export const PLUGIN_VERSION = "1.0";
