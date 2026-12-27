import { createShell } from "./shell.js";
import { schemas } from "../../schema.js";
export const tool_schemas = () => schemas("tools.bash");
export const create = (context) => createShell("bash", context);
export const load = (kind, body, params = {}, context = {}) => create(context)(kind, body, params);
