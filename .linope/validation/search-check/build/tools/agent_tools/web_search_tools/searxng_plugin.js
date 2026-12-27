import { loadSearch } from "./search.js";
import { schemas } from "../../schema.js";
export const CARD = {
    provider: "searxng",
    endpoint: "",
    api_key_env: "SEARXNG_URL",
};
export const tool_schemas = () => schemas("tools.searxng");
export const load = (kind, body, params = {}, context = {}) => loadSearch(CARD, kind, body, params, context);
export const PLUGIN_NAME = "searxng";
export const PLUGIN_VERSION = "1.0";
