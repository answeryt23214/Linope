import { dispatch } from "./files.js";
import { schemas } from "../../schema.js";
import { workspace_tool } from "../../profile.js";
import { object, } from "../../../types.js";
export const tool_schemas = () => schemas("tools.read_image");
export async function load(kind, body, params = {}, context = {}) {
    if (kind !== "tool")
        throw new Error(`Unsupported resource kind: ${kind}`);
    return dispatch("read_image", object(body), params, context);
}
export const capability_profile = (id, changes) => workspace_tool(id, changes, "read-only");
export const PLUGIN_NAME = "read_image";
export const PLUGIN_VERSION = "1.0";
