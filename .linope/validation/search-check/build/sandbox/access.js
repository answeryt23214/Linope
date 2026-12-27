import { privateConfig } from "../lp.js";
import { realpath, stat, readdir } from "node:fs/promises";
import path from "node:path";
import os from "node:os";
import { FILE_MODES as SANDBOX_MODES, READ_ONLY, WORKSPACE_WRITE, DANGER_FULL_ACCESS, } from "./contracts.js";
export { SANDBOX_MODES, READ_ONLY, WORKSPACE_WRITE, DANGER_FULL_ACCESS, };
export async function canonical(value) {
    const absolute = path.resolve(value.startsWith("~/") || value.startsWith("~\\")
        ? path.join(os.homedir(), value.slice(2))
        : value);
    try {
        return await realpath(absolute);
    }
    catch (error) {
        if (!["ENOENT", "ENOTDIR"].includes(error.code || "") ||
            path.dirname(absolute) === absolute)
            throw error;
        return path.join(await canonical(path.dirname(absolute)), path.basename(absolute));
    }
}
export function inside(root, target) {
    const rel = path.relative(root, target);
    return (rel === "" ||
        (!path.isAbsolute(rel) && rel !== ".." && !rel.startsWith(`..${path.sep}`)));
}
export async function host_roots() {
    if (process.platform !== "win32")
        return ["/"];
    const roots = [];
    for (const letter of "ABCDEFGHIJKLMNOPQRSTUVWXYZ")
        try {
            await stat(`${letter}:\\`);
            roots.push(`${letter}:\\`);
        }
        catch {
            /* unavailable drive */
        }
    return roots.length ? roots : [path.parse(process.cwd()).root];
}
export async function resolve_policy(request = {}) {
    const profile = privateConfig().profiles;
    const mode = String(request.mode ?? profile.mode), scope = String(request.scope ?? "workspace");
    if (!SANDBOX_MODES.includes(mode))
        throw new Error(`unknown sandbox mode: ${mode}`);
    if (!["host", "workspace"].includes(scope))
        throw new Error(`unknown sandbox scope: ${scope}`);
    const cwd = await canonical(String(request.cwd || process.cwd()));
    if (!(await stat(cwd)).isDirectory())
        throw new Error(`Sandbox cwd is not a directory: ${cwd}`);
    const roots = scope === "host" ? await host_roots() : [cwd];
    return {
        version: 1,
        mode,
        scope,
        cwd,
        roots,
        writable_roots: mode === WORKSPACE_WRITE ? roots : [],
        temp_root: os.tmpdir(),
        blocked_names: profile.sensitive.names,
        blocked_parts: profile.sensitive.parts,
        blocked_prefixes: profile.sensitive.prefixes,
        blocked_suffixes: profile.sensitive.suffixes,
    };
}
export function is_blocked(target, policy) {
    if (policy.mode === DANGER_FULL_ACCESS)
        return false;
    const parts = target.split(/[\\/]/), name = path.basename(target).toLowerCase();
    return (parts.some((p) => policy.blocked_parts.includes(p.toLowerCase())) ||
        !!policy.blocked_prefixes?.some((s) => name.startsWith(s)) ||
        policy.blocked_names.includes(name) ||
        policy.blocked_suffixes.some((s) => name.endsWith(s)));
}
export async function resolve_path(value, policy, write = false, base) {
    const expanded = value === "~"
        ? os.homedir()
        : value.startsWith("~/") || value.startsWith("~\\")
            ? path.join(os.homedir(), value.slice(2))
            : value;
    const raw = path.resolve(base || policy.cwd, expanded || "."), target = await canonical(raw);
    if (is_blocked(raw, policy) || is_blocked(target, policy))
        throw new Error("This path is blocked by the sandbox policy");
    if (!policy.roots.some((root) => inside(root, target)))
        throw new Error("This path is outside the sandbox policy");
    const writable = policy.mode === DANGER_FULL_ACCESS
        ? policy.roots
        : policy.mode === WORKSPACE_WRITE
            ? policy.writable_roots
            : [];
    if (write && !writable.some((root) => inside(root, target)))
        throw new Error("This path is read-only under the sandbox policy");
    return target;
}
export class SandboxFileAccess {
    policy;
    constructor(policy) {
        this.policy = policy;
    }
    resolve(value, write = false, base) {
        return resolve_path(value, this.policy, write, base);
    }
}
/** Walk without following directory symlinks; every yielded path is re-authorized. */
export async function* walk(root, files) {
    for (const entry of await readdir(root, { withFileTypes: true })) {
        if ([".git", ".hg", ".svn"].includes(entry.name))
            continue;
        const item = path.join(root, entry.name);
        let allowed;
        try {
            allowed = await files.resolve(item, false);
        }
        catch {
            continue;
        }
        if (entry.isDirectory())
            yield* walk(allowed, files);
        else if (entry.isFile())
            yield allowed;
    }
}
