import { SandboxUnavailableError, type ConfinedArgv, type RunnerFailureRule } from "../../sandbox/src/sandbox_plugin.js";
import type { JsonObject } from "../../../types.js";
export declare const PLATFORM_CHAINS: Record<string, string[]>;
export declare const STATIC_ENFORCEMENT: Record<string, "full" | "partial">;
export declare const DENIAL_SIGNATURES: Record<string, string[]>;
export declare const RUNNER_FAILURE_RULES: Record<string, RunnerFailureRule[]>;
export declare class LocalSandbox {
    readonly options: {
        platform?: string;
        runner_command?: string[];
        runner_failure_signatures?: string[];
        probe_timeout_ms?: number;
        probe?: (runner: string) => boolean;
    };
    private selected;
    constructor(options?: {
        platform?: string;
        runner_command?: string[];
        runner_failure_signatures?: string[];
        probe_timeout_ms?: number;
        probe?: (runner: string) => boolean;
    });
    private probe;
    confine(argv: string[], policy: JsonObject): Promise<ConfinedArgv>;
}
export { SandboxUnavailableError };
export declare const PLUGIN_NAME = "sandbox_local";
export declare const PLUGIN_VERSION = "1.0";
