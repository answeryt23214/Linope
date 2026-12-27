import { loadShell, ShellService } from "./shell.js";
import { schemas } from "../../schema.js";
export const tool_schemas = () => schemas("tools.bash_persistent");
export const create = (context) => {
    const service = new ShellService(context);
    return (kind, body, params = {}) => loadShell("bash", kind, body, params, context, service, true);
};
export const load = (kind, body, params = {}, context = {}) => create(context)(kind, body, params);
export const PLUGIN_NAME = "bash_persistent";
export const PLUGIN_VERSION = "1.0";
