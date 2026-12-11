import { realpath } from "node:fs/promises";
import os from "node:os";
import { host_roots } from "../../access.js";
import type { JsonObject } from "../../../types.js";
export async function canonical_path(value: string): Promise<string> {
  try {
    return await realpath(value);
  } catch {
    return value;
  }
}
export async function writable_roots(policy: JsonObject): Promise<string[]> {
  if (policy.mode !== "workspace-write") return [];
  let roots =
    Array.isArray(policy.writable_roots) && policy.writable_roots.length
      ? policy.writable_roots.map(String)
      : policy.scope === "host"
        ? await host_roots()
        : [
            String(
              policy.workspace_root || policy.workspaceRoot || policy.cwd || "",
            ),
            "/tmp",
            os.tmpdir(),
          ];
  return [...new Set(await Promise.all(roots.map(canonical_path)))];
}

export const PLUGIN_NAME = "sandbox_roots";

export const PLUGIN_VERSION = "1.0";
