import { load_card } from "../catalog.js";
import { type Interface } from "../model_API/model_interface/provider.js";
import { type CapabilityContext, type JsonObject } from "../../types.js";
export declare function load_interface(card: JsonObject): Interface;
export declare function build_payload(card: JsonObject, options?: JsonObject, context?: CapabilityContext): Promise<JsonObject>;
export declare function call_model(card?: string | JsonObject, options?: JsonObject, context?: CapabilityContext): Promise<import("./blocks.js").ModelTurn>;
export { load_card };
