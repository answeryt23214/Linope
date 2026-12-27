import { object } from "../types.js";
/** Static business function exports replace source-language introspection. */
export async function invoke(operations, kind, body) {
    if (kind !== "context")
        throw new Error(`Unsupported resource kind: ${kind}`);
    const row = object(body), name = String(row.operation || ""), fn = operations[name];
    if (typeof fn !== "function" || name.startsWith("_"))
        throw new Error(`Unknown context operation: ${name}`);
    if (!Array.isArray(row.args))
        throw new TypeError("context args must be an array");
    return Reflect.apply(fn, undefined, row.args);
}
