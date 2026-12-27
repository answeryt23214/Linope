import { load_named_card } from "../../model_runtime/model_main.js";
import { load_card } from "../../catalog.js";
import { declaration_from_card } from "../card_profile.js";
import type { CapabilityContext, JsonObject } from "../../../types.js";
export async function load(
  kind: string,
  body: unknown,
  callParams: JsonObject = {},
  context: CapabilityContext = {},
) {
  return load_named_card(
    "model.openai_response_model",
    kind,
    body,
    callParams,
    context,
  );
}
export async function capability_profile(
  id: string,
  changes: readonly (readonly [string, string])[] = [],
) {
  return declaration_from_card(
    id,
    await load_card("model.openai_response_model"),
    changes,
  );
}
