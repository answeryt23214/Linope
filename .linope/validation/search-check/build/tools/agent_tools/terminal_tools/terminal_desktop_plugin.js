import { DependencyUnavailable, object, failure, ok, } from "../../../types.js";
import { schemas } from "../../schema.js";
export const tool_schemas = () => schemas("tools.terminal_desktop");
export async function load(kind, body, _params = {}, context = {}) {
    if (kind !== "tool")
        throw new Error(`Unsupported resource kind: ${kind}`);
    try {
        if (!context.terminal)
            throw new DependencyUnavailable("terminal.call");
        return ok(await context.terminal.call("terminal_desktop", object(body), context.signal));
    }
    catch (error) {
        return failure(error);
    }
}
export const PLUGIN_NAME = "terminal_desktop";
export const PLUGIN_VERSION = "1.0";
