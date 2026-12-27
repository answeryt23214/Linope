import { type JsonObject, type CapabilityContext } from "../../../types.js";
export interface SearchCard {
    endpoint: string;
    api_key_env: string;
    provider: string;
}
export declare function normalize(provider: string, payload: JsonObject, limit: number): JsonObject[];
export declare function parseDuckDuckGo(html: string, limit: number): JsonObject[];
export declare function search(card: SearchCard, args: JsonObject, context?: CapabilityContext): Promise<string>;
export declare function loadSearch(card: SearchCard, kind: string, body: unknown, _params?: JsonObject, context?: CapabilityContext): Promise<string>;
