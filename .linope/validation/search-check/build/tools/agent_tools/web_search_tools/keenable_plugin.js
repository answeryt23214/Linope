import { loadSearch } from "./search.js";
import { schemas } from "../../schema.js";
export const CARD = {
    provider: "keenable",
    endpoint: "https://api.keenable.ai/v1/search",
    api_key_env: "KEENABLE_API_KEY",
};
export const tool_schemas = () => schemas("tools.keenable");
export const load = (kind, body, params = {}, context = {}) => loadSearch(CARD, kind, body, params, context);
export const PLUGIN_NAME = "keenable";
export const PLUGIN_VERSION = "1.0";
