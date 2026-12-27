import { DependencyUnavailable, object, failure, ok, } from "../../../types.js";
import { schemas } from "../../schema.js";
export const tool_schemas = () => schemas("tools.terminal_preview");
export async function load(kind, body, _params = {}, context = {}) {
    if (kind !== "tool")
        throw new Error(`Unsupported resource kind: ${kind}`);
    try {
        if (!context.terminal)
            throw new DependencyUnavailable("terminal.call");
        return ok(await context.terminal.call("terminal_preview", object(body), context.signal));
    }
    catch (error) {
        return failure(error);
    }
}
export const PLUGIN_NAME = "terminal_preview";
export const PLUGIN_VERSION = "1.0";
