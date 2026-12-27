import { loadSearch } from "./search.js";
import { schemas } from "../../schema.js";
export const CARD = {
    provider: "deepseek",
    endpoint: "https://api.deepseek.com/v1/tools/search",
    api_key_env: "DEEPSEEK_API_KEY",
};
export const tool_schemas = () => schemas("tools.deepseek");
export const load = (kind, body, params = {}, context = {}) => loadSearch(CARD, kind, body, params, context);
export const PLUGIN_NAME = "deepseek";
export const PLUGIN_VERSION = "1.0";
