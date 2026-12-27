import { dispatch } from "./files.js";
import { schemas } from "../../schema.js";
import { workspace_tool } from "../../profile.js";
import { object, } from "../../../types.js";
export const tool_schemas = () => schemas("tools.str_replace_editor");
export async function load(kind, body, params = {}, context = {}) {
    if (kind !== "tool")
        throw new Error(`Unsupported resource kind: ${kind}`);
    return dispatch("str_replace_editor", object(body), params, context);
}
export const capability_profile = (id, changes) => workspace_tool(id, changes, "workspace-write");
export const PLUGIN_NAME = "str_replace_editor";
export const PLUGIN_VERSION = "1.0";
