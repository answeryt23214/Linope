import { TerminalService } from "./terminal_plugin.js";
const services = new Map();
export function serviceFor(owner, context) {
    const existing = services.get(owner);
    if (existing)
        return existing;
    const created = new TerminalService(context);
    services.set(owner, created);
    return created;
}
export async function load(kind, body, _params = {}, context = {}) {
    if (kind !== "tool")
        throw new Error(`Unsupported resource kind: ${kind}`);
    const args = (body ?? {});
    const action = String(args.action || "terminal_open");
    const owner = context.owner?.instanceId || "local";
    return serviceFor(owner, context).call(action, args, context.signal);
}
export function dispose(owner) {
    services.delete(owner);
}
export const PLUGIN_NAME = "terminal_service";
export const PLUGIN_VERSION = "1.0";
