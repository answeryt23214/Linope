import {
  resolve_policy,
  READ_ONLY,
  WORKSPACE_WRITE,
  DANGER_FULL_ACCESS,
  SANDBOX_MODES,
} from "../../access.js";
export {
  resolve_policy,
  READ_ONLY,
  WORKSPACE_WRITE,
  DANGER_FULL_ACCESS,
  SANDBOX_MODES,
};
export const CONFINED_MODES: readonly string[] = [READ_ONLY, WORKSPACE_WRITE],
  ENFORCEMENT_FULL = "full",
  ENFORCEMENT_PARTIAL = "partial",
  SANDBOX_UNAVAILABLE = "SANDBOX_UNAVAILABLE";
export class SandboxUnavailableError extends Error {
  readonly code = SANDBOX_UNAVAILABLE;
  constructor(
    readonly mode: string,
    detail?: string,
  ) {
    super(
      `sandbox mode "${mode}" is requested but no sandbox backend is usable on this host; refusing to run the command unconfined.${detail ? " Runner failure: " + detail : ""}`,
    );
    this.name = "SandboxUnavailableError";
  }
}
export const is_sandbox_mode = (mode: string) =>
  SANDBOX_MODES.some((m) => m === mode);
export const is_confined_mode = (mode: string) => CONFINED_MODES.includes(mode);
export const requires_confine = (mode: string) => mode !== DANGER_FULL_ACCESS;
export function require_confined_mode(mode: string): string {
  if (!is_confined_mode(mode))
    throw new Error(
      `sandbox confine rejects "${mode}"; skip confine under danger-full-access`,
    );
  return mode;
}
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
export function confined_argv(
  argv: string[],
  o: Omit<ConfinedArgv, "argv">,
): ConfinedArgv {
  return { argv: [...argv], ...o };
}
export const PLUGIN_NAME = "sandbox_provider";

export const PLUGIN_VERSION = "1.0";
