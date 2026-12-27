import { privateConfig } from "../lp.js";
import type { Sensitive } from "./contracts.js";
import { realpath, stat, readdir, open, mkdir, lstat } from "node:fs/promises";
import { constants } from "node:fs";
import path from "node:path";
import os from "node:os";
import type { JsonObject } from "../types.js";

import {
  FILE_MODES as SANDBOX_MODES,
  READ_ONLY,
  WORKSPACE_WRITE,
  DANGER_FULL_ACCESS,
  type FileMode as SandboxMode,
} from "./contracts.js";
export {
  SANDBOX_MODES,
  READ_ONLY,
  WORKSPACE_WRITE,
  DANGER_FULL_ACCESS,
  type SandboxMode,
};
export interface FilePolicy {
  version: 1;
  scope: "host" | "workspace";
  mode: SandboxMode;
  cwd: string;
  roots: string[];
  writable_roots: string[];
  temp_root: string;
  blocked_names: string[];
  blocked_parts: string[];
  blocked_prefixes?: string[];
  blocked_suffixes: string[];
}
export async function canonical(value: string): Promise<string> {
  const absolute = path.resolve(
    value.startsWith("~/") || value.startsWith("~\\")
      ? path.join(os.homedir(), value.slice(2))
      : value,
  );
  try {
    return await realpath(absolute);
  } catch (error) {
    if (
      !["ENOENT", "ENOTDIR"].includes(
        (error as NodeJS.ErrnoException).code || "",
      ) ||
      path.dirname(absolute) === absolute
    )
      throw error;
    return path.join(
      await canonical(path.dirname(absolute)),
      path.basename(absolute),
    );
  }
}
export function inside(root: string, target: string): boolean {
  const rel = path.relative(root, target);
  return (
    rel === "" ||
    (!path.isAbsolute(rel) && rel !== ".." && !rel.startsWith(`..${path.sep}`))
  );
}
export async function host_roots(): Promise<string[]> {
  if (process.platform !== "win32") return ["/"];
  const roots: string[] = [];
  for (const letter of "ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    try {
      await stat(`${letter}:\\`);
      roots.push(`${letter}:\\`);
    } catch {
      /* unavailable drive */
    }
  return roots.length ? roots : [path.parse(process.cwd()).root];
}
export async function resolve_policy(
  request: JsonObject = {},
): Promise<FilePolicy> {
  const profile = privateConfig().profiles as {
    mode: SandboxMode;
    sensitive: Sensitive;
  };
  const mode = String(request.mode ?? profile.mode) as SandboxMode,
    scope = String(request.scope ?? "workspace") as "host" | "workspace";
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
export function is_blocked(target: string, policy: FilePolicy): boolean {
  if (policy.mode === DANGER_FULL_ACCESS) return false;
  const parts = target.split(/[\\/]/),
    name = path.basename(target).toLowerCase();
  return (
    parts.some((p) => policy.blocked_parts.includes(p.toLowerCase())) ||
    !!policy.blocked_prefixes?.some((s) => name.startsWith(s)) ||
    policy.blocked_names.includes(name) ||
    policy.blocked_suffixes.some((s) => name.endsWith(s))
  );
}
export async function resolve_path(
  value: string,
  policy: FilePolicy,
  write = false,
  base?: string,
): Promise<string> {
  const expanded =
    value === "~"
      ? os.homedir()
      : value.startsWith("~/") || value.startsWith("~\\")
        ? path.join(os.homedir(), value.slice(2))
        : value;
  const raw = path.resolve(base || policy.cwd, expanded || "."),
    target = await canonical(raw);
  if (is_blocked(raw, policy) || is_blocked(target, policy))
    throw new Error("This path is blocked by the sandbox policy");
  if (!policy.roots.some((root) => inside(root, target)))
    throw new Error("This path is outside the sandbox policy");
  const writable =
    policy.mode === DANGER_FULL_ACCESS
      ? policy.roots
      : policy.mode === WORKSPACE_WRITE
        ? policy.writable_roots
        : [];
  if (write && !writable.some((root) => inside(root, target)))
    throw new Error("This path is read-only under the sandbox policy");
  return target;
}
export interface FileScope {
  root: string;
  roots: string[] | null;
  mode?: SandboxMode | null;
  paths: string[] | null;
  target: string | null;
  denied: string[];
  writable: boolean;
  operations: string[];
  blocked: Sensitive | null;
}

const equal = (a: string, b: string) => path.relative(a, b) === "";
class Denied extends Error {}

export class SandboxFileAccess {
  constructor(
    readonly policy: FilePolicy,
    private readonly scope?: FileScope,
    private readonly check?: (operation: string) => void,
  ) {}

  static granted(
    cwd: string,
    scope: FileScope,
    check: (operation: string) => void,
  ) {
    const { blocked, root, writable } = scope;
    const roots = scope.roots ?? [root];
    return new SandboxFileAccess(
      {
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
      },
      scope,
      check,
    );
  }

  // The file handle authorizes cwd checks. The terminal runs under the
  // effective sandbox mode of this request, independently of file writes.
  async commandPolicy() {
    const scope = this.scope;
    if (!scope?.mode || !SANDBOX_MODES.includes(scope.mode))
      throw new Denied("Missing or invalid Shell sandbox mode");
    if (scope.paths || scope.target)
      throw new Denied("Shell cannot enforce a path-specific file grant");
    const writable_roots: string[] = [];
    if (scope.mode === WORKSPACE_WRITE) {
      for (const root of this.policy.roots) {
        // Check every root against the workspace and reject linked paths
        // before passing it to the platform runner.
        writable_roots.push(await this.resolve(root, false, undefined, "stat"));
      }
    }
    return {
      mode: scope.mode,
      workspace_root: this.policy.cwd,
      writable_roots,
    };
  }

  private allow(file: string, op: string) {
    this.check?.(op);
    const s = this.scope;
    if (
      is_blocked(file, this.policy) ||
      file.split(path.sep).some((p) => p.toLowerCase() === ".linope")
    )
      throw new Denied("This path is blocked by the sandbox policy");
    if (
      !this.policy.roots.some((root) => inside(root, file)) ||
      (s &&
        (!inside(this.policy.cwd, file) ||
          !inside(s.root, file) ||
          s.denied.some((p) => equal(p, file)) ||
          (s.paths &&
            !s.paths.some((p) =>
              equal(path.resolve(this.policy.cwd, p), file),
            )) ||
          (s.target && !inside(s.target, file))))
    )
      throw new Denied("This path is outside the sandbox policy");
    if (op === "write" || op === "mkdir") {
      if (
        this.policy.mode === READ_ONLY ||
        (s && (!s.target || !equal(s.target, file)))
      )
        throw new Denied("Write is outside the delegated request");
    }
  }

  async resolve(
    value: string,
    write = false,
    base?: string,
    op = write ? "write" : "read",
  ) {
    if (value.split(/[\\/]/).includes(".."))
      throw new Denied("Path leaves the authorized root");
    const raw = path.resolve(base || this.policy.cwd, value || ".");
    if (
      process.platform === "win32" &&
      raw
        .slice(path.parse(raw).root.length)
        .split(path.sep)
        .some((part) => /[:]|[. ]$/.test(part))
    )
      throw new Denied("Invalid file path");
    this.allow(raw, op);
    const file = await resolve_path(raw, this.policy, write);
    if (!equal(raw, file)) throw new Denied("Linked paths are not authorized");
    this.allow(file, op);
    return file;
  }

  private async regular(file: string, flags: number, op: string) {
    this.allow(file, op);
    const h = await open(
      file,
      flags | (constants.O_NOFOLLOW ?? 0) | (constants.O_NONBLOCK ?? 0),
    );
    try {
      const info = await h.stat();
      if (!info.isFile() || info.nlink !== 1)
        throw new Denied("Expected a single regular file");
      const actual = await realpath(
        process.platform === "linux" ? "/proc/self/fd/" + h.fd : file,
      );
      if (!equal(actual, file)) throw new Denied("File changed during open");
      this.allow(actual, op);
      return h;
    } catch (error) {
      await h.close();
      throw error;
    }
  }

  async read(value: string, base?: string) {
    const file = await this.resolve(value, false, base);
    const h = await this.regular(file, constants.O_RDONLY, "read");
    try {
      const data = await h.readFile();
      this.check?.("read");
      return data;
    } finally {
      await h.close();
    }
  }

  async write(value: string, data: string, base?: string, exclusive = false) {
    const file = await this.resolve(value, true, base);
    await mkdir(path.dirname(file), { recursive: true });
    await this.resolve(file, true);
    const h = await this.regular(
      file,
      constants.O_WRONLY |
        constants.O_CREAT |
        (exclusive ? constants.O_EXCL : 0),
      "write",
    );
    try {
      this.check?.("write");
      await h.truncate(0);
      this.check?.("write");
      await h.writeFile(data, "utf8");
    } finally {
      await h.close();
    }
  }

  async stat(value: string, base?: string) {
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

  async list(value: string) {
    const dir = await this.resolve(value, false, undefined, "list");
    const entries = await readdir(dir, { withFileTypes: true });
    this.check?.("list");
    return entries
      .filter((entry) => {
        if (!entry.isDirectory() && !entry.isFile()) return false;
        try {
          this.allow(path.join(dir, entry.name), "list");
          return true;
        } catch (err) {
          if (err instanceof Denied) return false;
          throw err;
        }
      })
      .sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
  }
}

/** The same authorized directory walk serves grep, find and file_ops. */
export async function* walk(
  root: string,
  files: SandboxFileAccess,
): AsyncGenerator<string> {
  for (const entry of await files.list(root)) {
    if ([".git", ".hg", ".svn", ".linope"].includes(entry.name)) continue;
    const item = path.join(root, entry.name);
    if (entry.isDirectory()) yield* walk(item, files);
    else yield item;
  }
}
