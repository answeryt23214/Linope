import { privateConfig } from "../lp.js";
import { inside } from "./access.js";
import { require_sandbox_mode } from "./sandbox-policy/src/session_mode_plugin.js";
export function resolveRange(input) {
    const profiles = privateConfig().profiles;
    if (!profiles?.resources)
        throw new Error("Trusted policy profiles are missing");
    const mode = require_sandbox_mode(input.mode ?? profiles.mode);
    const subject = input.subject;
    const rules = subject && profiles.subjects;
    const limits = rules &&
        (rules[subject.instance_id ?? ""] ??
            rules[subject.capability] ??
            rules["*"] ??
            []);
    const resources = input.request.map((item) => narrow(item, input, profiles, mode, limits));
    return {
        id: profiles.id,
        version: profiles.version,
        resources,
        ...(input.disabled?.length ? { disabled: input.disabled } : {}),
    };
}
function strings(raw) {
    if (!Array.isArray(raw) || raw.some((x) => typeof x !== "string" || !x))
        throw new Error("Invalid policy range");
    return raw;
}
function narrow(item, input, profiles, mode, limits) {
    const match = (rows) => rows.find((r) => r.kind === item.kind && r.alias === item.alias) ??
        rows.find((r) => r.kind === item.kind && !r.alias);
    const constraints = { ...item.constraints };
    let operations = strings(item.operations ?? []).filter((op) => profiles.resources[item.kind]?.includes(op));
    let share = !!item.share;
    if (item.kind === "file") {
        operations = operations.filter((op) => profiles.modes[mode].includes(op));
        constraints.mode = mode;
        constraints.blocked = profiles.sensitive;
        if (constraints.roots !== undefined || input.workspace)
            constraints.roots = strings(constraints.roots ?? [input.workspace]);
    }
    for (const rows of [input.ceiling?.resources, limits]) {
        if (!rows)
            continue;
        const limit = match(rows);
        operations = operations.filter((op) => limit?.operations?.includes(op));
        share = share && !!limit?.share;
        for (const [key, value] of Object.entries(limit?.constraints ?? {})) {
            if (key === "roots") {
                const roots = strings(value);
                const requested = constraints.roots === undefined ? roots : strings(constraints.roots);
                constraints.roots = [
                    ...new Set(requested.flatMap((path) => roots.flatMap((root) => inside(root, path) ? [path] : inside(path, root) ? [root] : []))),
                ];
            }
            else if (["names", "targets", "tools", "paths"].includes(key)) {
                const allowed = strings(value);
                constraints[key] =
                    constraints[key] === undefined
                        ? allowed
                        : strings(constraints[key]).filter((x) => allowed.includes(x));
            }
            else if (key === "mode" && value === "read-only") {
                operations = operations.filter((op) => profiles.modes["read-only"].includes(op));
                constraints.mode = value;
            }
        }
    }
    return {
        kind: item.kind,
        alias: item.alias ?? "",
        operations,
        share,
        constraints,
    };
}
export async function load(kind, body) {
    if (kind !== "resolve")
        throw new Error("Only policy resolution is supported");
    const input = body;
    if (!Array.isArray(input?.request))
        throw new Error("request must be a list");
    const result = resolveRange(input);
    return {
        ...result,
        base_version: input.base_version,
        subject: input.subject,
    };
}
export const PLUGIN_NAME = "sandbox_policy";
export const PLUGIN_VERSION = "1.0";
