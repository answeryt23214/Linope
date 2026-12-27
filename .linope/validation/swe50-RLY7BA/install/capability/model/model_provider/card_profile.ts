import { context_limit } from "../catalog.js";
import type { JsonObject } from "../../types.js";
export const UNSET = "UNSET";
export interface ModelConfiguration {
  capability: string;
  card_id: string;
  provider: string;
  model: string;
  context_limit: number;
  call_params: JsonObject;
  api_key_env: string;
}
export async function declaration_from_card(
  capability: string,
  card: JsonObject,
  changes: readonly (readonly [string, string])[] = [],
): Promise<ModelConfiguration> {
  const parameters = (card.parameters as JsonObject) ?? {};
  const call_params: JsonObject = Object.fromEntries(
    Object.entries(parameters).filter(([, value]) => value !== UNSET),
  );
  const known = new Set([
    ...Object.keys(parameters),
    "model",
    "provider",
    "base_url",
    "stream",
    "permission",
    "capabilities",
  ]);
  let provider = String(card.provider),
    model = String(card.model);
  for (const [topic, raw] of changes) {
    if (!known.has(topic)) throw new Error(`Unknown topic: ${topic}`);
    let value: unknown = raw;
    try {
      value = JSON.parse(raw);
    } catch {
      /* plain string */
    }
    if (topic === "capabilities" && typeof value === "string")
      value = value
        .split(",")
        .map((x) => x.trim())
        .filter(Boolean);
    if (topic === "model") model = String(value);
    else if (topic === "provider") provider = String(value);
    else call_params[topic] = value;
  }
  if (!("base_url" in call_params) && card.base_url && card.base_url !== UNSET)
    call_params.base_url = card.base_url;
  call_params.model = model;
  return {
    capability,
    card_id: String(card.card_id || capability.split(".").at(-1)),
    provider,
    model,
    context_limit: await context_limit(model),
    call_params,
    api_key_env: String(card.api_key_env || ""),
  };
}
export const model_configuration_from_card = declaration_from_card;
