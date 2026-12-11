import type { JsonObject } from "../../../types.js";
import { writable_roots } from "../../sandbox/src/roots_plugin.js";
export function bwrap_profile_args(policy: JsonObject): string[] {
  const write = policy.mode === "workspace-write",
    host = policy.scope === "host",
    args = [
      host && write ? "--bind" : "--ro-bind",
      "/",
      "/",
      "--dev",
      "/dev",
      "--proc",
      "/proc",
      "--die-with-parent",
    ];
  if (write && !host) {
    args.push("--tmpfs", "/tmp");
    const roots =
      Array.isArray(policy.writable_roots) && policy.writable_roots.length
        ? policy.writable_roots
        : [policy.workspace_root || policy.workspaceRoot];
    for (const root of roots) args.push("--bind", String(root), String(root));
  }
  return args;
}
export function landlock_profile_args(policy: JsonObject): string[] {
  const roots = ["/dev/null"];
  if (policy.mode === "workspace-write")
    roots.push(
      ...(Array.isArray(policy.writable_roots) && policy.writable_roots.length
        ? policy.writable_roots.map(String)
        : ["/tmp", String(policy.workspace_root || policy.workspaceRoot)]),
    );
  return ["--ro", "/", ...roots.flatMap((root) => ["--rw", root])];
}
export async function seatbelt_profile_args(
  policy: JsonObject,
): Promise<string[]> {
  const quote = (s: string) => JSON.stringify(s),
    forms = [
      "(version 1)",
      "(allow default)",
      "(deny file-write*)",
      `(allow file-write* (literal ${quote("/dev/null")}))`,
    ],
    roots = await writable_roots(policy);
  if (roots.length)
    forms.push(
      `(allow file-write* ${roots.map((root) => `(subpath ${quote(root)})`).join(" ")})`,
    );
  return ["-p", forms.join(" ")];
}

export const PLUGIN_NAME = "sandbox_profiles";

export const PLUGIN_VERSION = "1.0";
