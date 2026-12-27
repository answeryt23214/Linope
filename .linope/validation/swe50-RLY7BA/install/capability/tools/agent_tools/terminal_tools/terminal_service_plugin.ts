import { TerminalService } from "./terminal_plugin.js";
import type { CapabilityContext, JsonObject } from "../../../types.js";

const services = new Map<string, TerminalService>();

export function serviceFor(owner: string, context: CapabilityContext): TerminalService {
  const existing = services.get(owner);
  if (existing) return existing;
  const created = new TerminalService(context);
  services.set(owner, created);
  return created;
}

export async function load(
  kind: string,
  body: unknown,
  _params: JsonObject = {},
  context: CapabilityContext = {},
): Promise<JsonObject> {
  if (kind !== "tool") throw new Error(`Unsupported resource kind: ${kind}`);
  const args = (body ?? {}) as JsonObject;
  const action = String(args.action || "terminal_open");
  const owner = context.owner?.instanceId || "local";
  return serviceFor(owner, context).call(action, args, context.signal);
}

export function dispose(owner: string): void {
  services.delete(owner);
}

export const PLUGIN_NAME = "terminal_service";
export const PLUGIN_VERSION = "1.0";
