import { loadShell, ShellService } from "./shell.js";
import { schemas } from "../../schema.js";
export const tool_schemas = () => schemas("tools.bash");
export const create = (context) => {
    const service = new ShellService(context);
    return (kind, body, params = {}) => loadShell("bash", kind, body, params, context, service, false);
};
export const load = (kind, body, params = {}, context = {}) => create(context)(kind, body, params);
