import { object, type JsonObject } from "../../../types.js";
import {
  require_sandbox_mode,
  effective_sandbox_mode,
} from "./session_mode_plugin.js";
import { canonical } from "../../access.js";
export function render_policy_context(policy: JsonObject): string {
  if (policy.mode === "read-only")
    return "Current Linope file policy: read-only. Any available operation enforced by the Linope file sandbox cannot modify files in the standing mode. Do not refuse a required modification from this policy alone: try an available tool normally and follow any denial and escalation guidance it returns.";
  if (policy.mode === "workspace-write")
    return `Current Linope file policy: workspace-write. Any available operation enforced by the Linope file sandbox may modify files under the session workspace: ${JSON.stringify(policy.workspace_root || policy.workspaceRoot)}. Some platform temporary areas may also be writable.`;
  if (policy.mode === "danger-full-access")
    return "Current Linope file policy: danger-full-access. The Linope file sandbox does not restrict file modifications by available operations.";
  throw new Error(`unreachable sandbox mode: ${policy.mode}`);
}
export class SandboxPolicy {
  constructor(
    readonly options: {
      canonical_path?: (s: string) => string | Promise<string>;
      effective_mode?: (events: JsonObject[]) => string | null;
      mode?: string;
      workspace_root?: string;
      scope?: string;
    } = {},
  ) {
    require_sandbox_mode(options.mode || "read-only");
  }
  async resolve(request: JsonObject = {}): Promise<JsonObject> {
    const session = request.session ? object(request.session) : {},
      header = object(session.header || {}),
      events = Array.isArray(session.events)
        ? (session.events as JsonObject[])
        : [],
      mode =
        request.mode != null
          ? require_sandbox_mode(String(request.mode))
          : (this.options.effective_mode || effective_sandbox_mode)(events) ||
            this.options.mode ||
            "read-only",
      cwd = await (this.options.canonical_path || canonical)(
        String(
          header.cwd ||
            session.cwd ||
            this.options.workspace_root ||
            process.cwd(),
        ),
      );
    return {
      mode,
      scope: this.options.scope || "host",
      workspace_root: cwd,
      cwd,
      ...(session.id || session.session_id
        ? { session_id: session.id || session.session_id }
        : {}),
    };
  }
  async render(request: JsonObject = {}): Promise<string> {
    return request.session
      ? render_policy_context(await this.resolve(request))
      : "";
  }
}
export const build_policy = (
  options: ConstructorParameters<typeof SandboxPolicy>[0],
) => new SandboxPolicy(options);

export const PLUGIN_NAME = "sandbox_policy";

export const PLUGIN_VERSION = "1.0";
