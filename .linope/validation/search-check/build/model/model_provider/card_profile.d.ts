import type { JsonObject } from "../../types.js";
export declare const UNSET = "UNSET";
export interface ModelConfiguration {
    capability: string;
    card_id: string;
    provider: string;
    model: string;
    context_limit: number;
    call_params: JsonObject;
    api_key_env: string;
}
export declare function declaration_from_card(capability: string, card: JsonObject, changes?: readonly (readonly [string, string])[]): Promise<ModelConfiguration>;
export declare const model_configuration_from_card: typeof declaration_from_card;
