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
export declare class SandboxFileAccess {
    readonly policy: FilePolicy;
    constructor(policy: FilePolicy);
    resolve(value: string, write?: boolean, base?: string): Promise<string>;
}
/** Walk without following directory symlinks; every yielded path is re-authorized. */
export declare function walk(root: string, files: {
    resolve(value: string, write: boolean, base?: string): string | Promise<string>;
}): AsyncGenerator<string>;
