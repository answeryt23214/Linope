import { resolve_policy, READ_ONLY, WORKSPACE_WRITE, DANGER_FULL_ACCESS, SANDBOX_MODES, } from "../../access.js";
export { resolve_policy, READ_ONLY, WORKSPACE_WRITE, DANGER_FULL_ACCESS, SANDBOX_MODES, };
export const CONFINED_MODES = [READ_ONLY, WORKSPACE_WRITE], ENFORCEMENT_FULL = "full", ENFORCEMENT_PARTIAL = "partial", SANDBOX_UNAVAILABLE = "SANDBOX_UNAVAILABLE";
export class SandboxUnavailableError extends Error {
    mode;
    code = SANDBOX_UNAVAILABLE;
    constructor(mode, detail) {
        super(`sandbox mode "${mode}" is requested but no sandbox backend is usable on this host; refusing to run the command unconfined.${detail ? " Runner failure: " + detail : ""}`);
        this.mode = mode;
        this.name = "SandboxUnavailableError";
    }
}
export const is_sandbox_mode = (mode) => SANDBOX_MODES.some((m) => m === mode);
export const is_confined_mode = (mode) => CONFINED_MODES.includes(mode);
export const requires_confine = (mode) => mode !== DANGER_FULL_ACCESS;
export function require_confined_mode(mode) {
    if (!is_confined_mode(mode))
        throw new Error(`sandbox confine rejects "${mode}"; skip confine under danger-full-access`);
    return mode;
}
export function confined_argv(argv, o) {
    return { argv: [...argv], ...o };
}
export const PLUGIN_NAME = "sandbox_provider";
export const PLUGIN_VERSION = "1.0";
