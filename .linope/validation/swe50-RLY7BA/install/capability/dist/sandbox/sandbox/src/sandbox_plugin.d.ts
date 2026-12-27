import { resolve_policy, READ_ONLY, WORKSPACE_WRITE, DANGER_FULL_ACCESS, SANDBOX_MODES } from "../../access.js";
export { resolve_policy, READ_ONLY, WORKSPACE_WRITE, DANGER_FULL_ACCESS, SANDBOX_MODES, };
export declare const CONFINED_MODES: readonly string[], ENFORCEMENT_FULL = "full", ENFORCEMENT_PARTIAL = "partial", SANDBOX_UNAVAILABLE = "SANDBOX_UNAVAILABLE";
export declare class SandboxUnavailableError extends Error {
    readonly mode: string;
    readonly code = "SANDBOX_UNAVAILABLE";
    constructor(mode: string, detail?: string);
}
export declare const is_sandbox_mode: (mode: string) => boolean;
export declare const is_confined_mode: (mode: string) => boolean;
export declare const requires_confine: (mode: string) => boolean;
export declare function require_confined_mode(mode: string): string;
export interface RunnerFailureRule {
    allowed_exit_codes?: number[];
    fatal_signatures: string[];
    informational_lines?: string[];
}
export interface ConfinedArgv {
    argv: string[];
    enforcement: "full" | "partial" | "host" | "none";
    denial_signatures: string[];
    runner_failure_rules: RunnerFailureRule[];
}
export declare function confined_argv(argv: string[], o: Omit<ConfinedArgv, "argv">): ConfinedArgv;
export declare const PLUGIN_NAME = "sandbox_provider";
export declare const PLUGIN_VERSION = "1.0";
