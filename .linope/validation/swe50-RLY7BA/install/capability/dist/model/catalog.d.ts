import { type JsonObject } from "../types.js";
export interface Catalog {
    version: number;
    models: Record<string, {
        card: string;
        required_files?: string[];
    }>;
    context_limits: {
        fallback: number;
        models: Record<string, number>;
    };
}
export declare function load_catalog(): Promise<Catalog>;
export declare function load_card(card: string): Promise<JsonObject>;
export declare function context_limit(model: string): Promise<number>;
export declare function discover_model_cards(): Promise<JsonObject[]>;
