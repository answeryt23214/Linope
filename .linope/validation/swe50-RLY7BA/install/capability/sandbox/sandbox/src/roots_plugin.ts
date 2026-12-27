import { canonical } from "../../access.js";
import type { JsonObject } from "../../../types.js";
export const canonical_path = canonical;
export async function writable_roots(policy: JsonObject): Promise<string[]> {
  if (policy.mode !== "workspace-write") return [];
  const roots = Array.isArray(policy.writable_roots)
    ? policy.writable_roots
    : [];
  return [
    ...new Set(
      await Promise.all(
        roots.map((path) => {
          if (typeof path !== "string" || !path)
            throw new Error("Invalid writable root");
          return canonical(path);
        }),
      ),
    ),
  ];
}
export const PLUGIN_NAME = "sandbox_roots";

export const PLUGIN_VERSION = "1.0";
