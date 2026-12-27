import { loadSearch } from "./search.js";
import { schemas } from "../../schema.js";
export const CARD = {
    provider: "firecrawl",
    endpoint: "https://api.firecrawl.dev/v2/search",
    api_key_env: "FIRECRAWL_API_KEY",
};
export const tool_schemas = () => schemas("tools.firecrawl");
export const load = (kind, body, params = {}, context = {}) => loadSearch(CARD, kind, body, params, context);
export const PLUGIN_NAME = "firecrawl";
export const PLUGIN_VERSION = "1.0";
