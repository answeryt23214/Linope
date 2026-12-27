import { createShell } from "./shell.js";
import { schemas } from "../../schema.js";
export const tool_schemas = () => schemas("tools.bash_persistent");
export const create = (context) => createShell("bash", context, true);
export const load = (kind, body, params = {}, context = {}) => create(context)(kind, body, params);
export const PLUGIN_NAME = "bash_persistent";
export const PLUGIN_VERSION = "1.0";
