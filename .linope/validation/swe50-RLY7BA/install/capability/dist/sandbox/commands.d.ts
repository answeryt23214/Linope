import type { CapabilityContext, CommandResult, JsonObject } from "../types.js";
import { LocalSandbox } from "./sandbox-local/src/sandbox_local_plugin.js";
export declare function killOwnedProcess(pid: number): void;
export declare function runProcess(argv: string[], options: {
    cwd: string;
    timeoutMs: number;
    signal?: AbortSignal;
    env?: NodeJS.ProcessEnv;
}): Promise<CommandResult>;
/** Explicit local command dependency. This module creates no kernel or frontend connection. */
export declare function createCommands(policy: JsonObject, sandbox?: LocalSandbox): NonNullable<CapabilityContext["commands"]>;
