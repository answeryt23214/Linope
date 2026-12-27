import { load_named_card } from "../../model_runtime/model_main.js";
import { load_card } from "../../catalog.js";
import { declaration_from_card } from "../card_profile.js";
export async function load(kind, body, callParams = {}, context = {}) {
    return load_named_card("model.openai_response_model", kind, body, callParams, context);
}
export async function capability_profile(id, changes = []) {
    return declaration_from_card(id, await load_card("model.openai_response_model"), changes);
}
