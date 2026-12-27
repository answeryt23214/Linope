import type { Sensitive } from "./contracts.js";
import type { JsonObject } from "../types.js";
import { FILE_MODES as SANDBOX_MODES, READ_ONLY, WORKSPACE_WRITE, DANGER_FULL_ACCESS, type FileMode as SandboxMode } from "./contracts.js";
export { SANDBOX_MODES, READ_ONLY, WORKSPACE_WRITE, DANGER_FULL_ACCESS, type SandboxMode, };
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
export declare function canonical(value: string): Promise<string>;
export declare function inside(root: string, target: string): boolean;
export declare function host_roots(): Promise<string[]>;
export declare function resolve_policy(request?: JsonObject): Promise<FilePolicy>;
export declare function is_blocked(target: string, policy: FilePolicy): boolean;
export declare function resolve_path(value: string, policy: FilePolicy, write?: boolean, base?: string): Promise<string>;
export interface FileScope {
    root: string;
    roots: string[] | null;
    paths: string[] | null;
    target: string | null;
    denied: string[];
    writable: boolean;
    operations: string[];
    blocked: Sensitive | null;
}
export declare class SandboxFileAccess {
    readonly policy: FilePolicy;
    private readonly scope?;
    private readonly check?;
    constructor(policy: FilePolicy, scope?: FileScope | undefined, check?: ((operation: string) => void) | undefined);
    static granted(cwd: string, scope: FileScope, check: (operation: string) => void): SandboxFileAccess;
    private allow;
    resolve(value: string, write?: boolean, base?: string, op?: string): Promise<string>;
    private regular;
    read(value: string, base?: string): Promise<NonSharedBuffer>;
    write(value: string, data: string, base?: string, exclusive?: boolean): Promise<void>;
    stat(value: string, base?: string): Promise<{
        path: string;
        is_dir: boolean;
        mtime_ms: number;
        size: number;
    }>;
    list(value: string): Promise<import("fs").Dirent<string>[]>;
}
/** The same authorized directory walk serves grep, find and file_ops. */
export declare function walk(root: string, files: SandboxFileAccess): AsyncGenerator<string>;
