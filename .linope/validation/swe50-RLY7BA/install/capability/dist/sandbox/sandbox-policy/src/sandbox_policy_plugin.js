import { object } from "../../../types.js";
import { require_sandbox_mode, effective_sandbox_mode, } from "./session_mode_plugin.js";
import { canonical } from "../../access.js";
export function render_policy_context(policy) {
    if (policy.mode === "read-only")
        return "Current Linope file policy: read-only. Any available operation enforced by the Linope file sandbox cannot modify files in the standing mode. Do not refuse a required modification from this policy alone: try an available tool normally and follow any denial and escalation guidance it returns.";
    if (policy.mode === "workspace-write")
        return `Current Linope file policy: workspace-write. Any available operation enforced by the Linope file sandbox may modify files under the session workspace: ${JSON.stringify(policy.workspace_root || policy.workspaceRoot)}. Some platform temporary areas may also be writable.`;
    if (policy.mode === "danger-full-access")
        return "Current Linope file policy: danger-full-access. The Linope file sandbox does not restrict file modifications by available operations.";
    throw new Error(`unreachable sandbox mode: ${policy.mode}`);
}
export class SandboxPolicy {
    options;
    constructor(options = {}) {
        this.options = options;
        require_sandbox_mode(options.mode || "read-only");
    }
    async resolve(request = {}) {
        const session = request.session ? object(request.session) : {}, header = object(session.header || {}), events = Array.isArray(session.events)
            ? session.events
            : [], mode = request.mode === "read-only"
            ? "read-only"
            : (this.options.effective_mode || effective_sandbox_mode)(events) ||
                this.options.mode ||
                "read-only", cwd = await (this.options.canonical_path || canonical)(String(header.cwd ||
            session.cwd ||
            this.options.workspace_root ||
            process.cwd()));
        return {
            mode,
            scope: this.options.scope ?? "workspace",
            workspace_root: cwd,
            cwd,
            ...(session.id || session.session_id
                ? { session_id: session.id || session.session_id }
                : {}),
        };
    }
    async render(request = {}) {
        return request.session
            ? render_policy_context(await this.resolve(request))
            : "";
    }
}
export const build_policy = (options) => new SandboxPolicy(options);
export const PLUGIN_NAME = "sandbox_policy";
export const PLUGIN_VERSION = "1.0";
