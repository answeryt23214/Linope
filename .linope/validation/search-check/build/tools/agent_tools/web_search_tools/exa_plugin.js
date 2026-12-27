import { loadSearch } from "./search.js";
import { schemas } from "../../schema.js";
export const CARD = {
    provider: "exa",
    endpoint: "https://api.exa.ai/search",
    api_key_env: "EXA_API_KEY",
};
export const tool_schemas = () => schemas("tools.exa");
export const load = (kind, body, params = {}, context = {}) => loadSearch(CARD, kind, body, params, context);
export const PLUGIN_NAME = "exa";
export const PLUGIN_VERSION = "1.0";
