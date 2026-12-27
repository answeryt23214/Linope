import { privateConfig } from "../lp.js";
import { realpath, stat, readdir, open, mkdir, lstat } from "node:fs/promises";
import { constants } from "node:fs";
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
const equal = (a, b) => path.relative(a, b) === "";
class Denied extends Error {
}
export class SandboxFileAccess {
    policy;
    scope;
    check;
    constructor(policy, scope, check) {
        this.policy = policy;
        this.scope = scope;
        this.check = check;
    }
    static granted(cwd, scope, check) {
        const { blocked, root, writable } = scope;
        const roots = scope.roots ?? [root];
        return new SandboxFileAccess({
            version: 1,
            scope: "workspace",
            cwd,
            roots,
            mode: writable ? WORKSPACE_WRITE : READ_ONLY,
            writable_roots: writable ? roots : [],
            temp_root: os.tmpdir(),
            blocked_names: blocked?.names ?? [],
            blocked_parts: blocked?.parts ?? [],
            blocked_prefixes: blocked?.prefixes ?? [],
            blocked_suffixes: blocked?.suffixes ?? [],
        }, scope, check);
    }
    allow(file, op) {
        this.check?.(op);
        const s = this.scope;
        if (is_blocked(file, this.policy) ||
            file.split(path.sep).some((p) => p.toLowerCase() === ".linope"))
            throw new Denied("This path is blocked by the sandbox policy");
        if (!this.policy.roots.some((root) => inside(root, file)) ||
            (s &&
                (!inside(this.policy.cwd, file) ||
                    !inside(s.root, file) ||
                    s.denied.some((p) => equal(p, file)) ||
                    (s.paths &&
                        !s.paths.some((p) => equal(path.resolve(this.policy.cwd, p), file))) ||
                    (s.target && !inside(s.target, file)))))
            throw new Denied("This path is outside the sandbox policy");
        if (op === "write" || op === "mkdir") {
            if (this.policy.mode === READ_ONLY ||
                (s && (!s.target || !equal(s.target, file))))
                throw new Denied("Write is outside the delegated request");
        }
    }
    async resolve(value, write = false, base, op = write ? "write" : "read") {
        if (value.split(/[\\/]/).includes(".."))
            throw new Denied("Path leaves the authorized root");
        const raw = path.resolve(base || this.policy.cwd, value || ".");
        if (process.platform === "win32" &&
            raw
                .slice(path.parse(raw).root.length)
                .split(path.sep)
                .some((part) => /[:]|[. ]$/.test(part)))
            throw new Denied("Invalid file path");
        this.allow(raw, op);
        const file = await resolve_path(raw, this.policy, write);
        if (!equal(raw, file))
            throw new Denied("Linked paths are not authorized");
        this.allow(file, op);
        return file;
    }
    async regular(file, flags, op) {
        this.allow(file, op);
        const h = await open(file, flags | (constants.O_NOFOLLOW ?? 0) | (constants.O_NONBLOCK ?? 0));
        try {
            const info = await h.stat();
            if (!info.isFile() || info.nlink !== 1)
                throw new Denied("Expected a single regular file");
            const actual = await realpath(process.platform === "linux" ? "/proc/self/fd/" + h.fd : file);
            if (!equal(actual, file))
                throw new Denied("File changed during open");
            this.allow(actual, op);
            return h;
        }
        catch (error) {
            await h.close();
            throw error;
        }
    }
    async read(value, base) {
        const file = await this.resolve(value, false, base);
        const h = await this.regular(file, constants.O_RDONLY, "read");
        try {
            const data = await h.readFile();
            this.check?.("read");
            return data;
        }
        finally {
            await h.close();
        }
    }
    async write(value, data, base, exclusive = false) {
        const file = await this.resolve(value, true, base);
        await mkdir(path.dirname(file), { recursive: true });
        await this.resolve(file, true);
        const h = await this.regular(file, constants.O_WRONLY |
            constants.O_CREAT |
            (exclusive ? constants.O_EXCL : 0), "write");
        try {
            this.check?.("write");
            await h.truncate(0);
            this.check?.("write");
            await h.writeFile(data, "utf8");
        }
        finally {
            await h.close();
        }
    }
    async stat(value, base) {
        const file = await this.resolve(value, false, base, "stat");
        const info = await lstat(file);
        if (info.isSymbolicLink() || (info.isFile() && info.nlink !== 1))
            throw new Denied("Linked files are not authorized");
        return {
            path: file,
            is_dir: info.isDirectory(),
            mtime_ms: info.mtimeMs,
            size: info.size,
        };
    }
    async list(value) {
        const dir = await this.resolve(value, false, undefined, "list");
        const entries = await readdir(dir, { withFileTypes: true });
        this.check?.("list");
        return entries
            .filter((entry) => {
            if (!entry.isDirectory() && !entry.isFile())
                return false;
            try {
                this.allow(path.join(dir, entry.name), "list");
                return true;
            }
            catch (err) {
                if (err instanceof Denied)
                    return false;
                throw err;
            }
        })
            .sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
    }
}
/** The same authorized directory walk serves grep, find and file_ops. */
export async function* walk(root, files) {
    for (const entry of await files.list(root)) {
        if ([".git", ".hg", ".svn", ".linope"].includes(entry.name))
            continue;
        const item = path.join(root, entry.name);
        if (entry.isDirectory())
            yield* walk(item, files);
        else
            yield item;
    }
}
