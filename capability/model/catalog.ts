import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { dirname, isAbsolute, join } from "node:path";
import { object, type JsonObject } from "../types.js";
export const MODEL_ROOT = dirname(fileURLToPath(import.meta.url));
export interface Catalog {
  version: number;
  models: Record<string, { card: string; required_files?: string[] }>;
  context_limits: { fallback: number; models: Record<string, number> };
}
export async function load_catalog(): Promise<Catalog> {
  const raw = object(
    JSON.parse(await readFile(join(MODEL_ROOT, "catalog.json"), "utf8")),
  );
  if (raw.version !== 1) throw new Error("Unsupported model catalog");
  return raw as unknown as Catalog;
}
export async function load_card(card: string): Promise<JsonObject> {
  const name = card.startsWith("model.")
    ? card
    : `model.${card.replace(/\.json$/, "")}`;
  const entry = (await load_catalog()).models[name];
  const path = isAbsolute(card)
    ? card
    : entry
      ? join(MODEL_ROOT, entry.card)
      : undefined;
  if (!path) throw new Error(`Model card is not declared: ${card}`);
  return object(JSON.parse(await readFile(path, "utf8")));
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
