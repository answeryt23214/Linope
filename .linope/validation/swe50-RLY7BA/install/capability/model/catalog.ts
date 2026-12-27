import { allDescriptors, descriptor } from "../lp.js";
import { object, type JsonObject } from "../types.js";

export interface Catalog {
  version: number;
  models: Record<string, { card: string; required_files?: string[] }>;
  context_limits: { fallback: number; models: Record<string, number> };
}

function modelDescriptor(card: string) {
  const name = card.startsWith("model.")
    ? card
    : `model.${card.replace(/\.json$/, "")}`;
  return descriptor(name);
}

export async function load_catalog(): Promise<Catalog> {
  const models: Catalog["models"] = {};
  let context_limits: Catalog["context_limits"] = { fallback: 256000, models: {} };
  for (const item of allDescriptors()) {
    if (!item.id.startsWith("model.") || !item.model) continue;
    const model = object(item.model);
    models[item.id] = {
      card: item.id,
      required_files: Array.isArray(model.required_files)
        ? (model.required_files as string[])
        : [],
    };
    if (model.context_limits) context_limits = model.context_limits as Catalog["context_limits"];
  }
  return { version: 1, models, context_limits };
}

export async function load_card(card: string): Promise<JsonObject> {
  const item = modelDescriptor(card);
  const model = object(item.model ?? {});
  if (!model.card) throw new Error(`Model card is not declared: ${card}`);
  return object(model.card);
}

export async function context_limit(model: string): Promise<number> {
  const rules = (await load_catalog()).context_limits;
  const pattern = Object.keys(rules.models)
    .sort((a, b) => b.length - a.length || a.localeCompare(b))
    .find((key) => model.toLowerCase().includes(key));
  return pattern ? rules.models[pattern] : rules.fallback;
}

export async function discover_model_cards(): Promise<JsonObject[]> {
  const catalog = await load_catalog();
  return Promise.all(
    Object.keys(catalog.models)
      .sort()
      .map(async (capability) => {
        try {
          const card = await load_card(capability);
          return {
            ...card,
            capability,
            ready: true,
            error: null,
            context_limit: await context_limit(String(card.model ?? "")),
          };
        } catch (error) {
          return { capability, ready: false, error: String(error) };
        }
      }),
  );
}
