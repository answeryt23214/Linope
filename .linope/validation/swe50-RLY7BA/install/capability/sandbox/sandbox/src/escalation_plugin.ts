import { object, type JsonObject } from "../../../types.js";
export const WIDER_MODES: Record<string, string[]> = {
    "read-only": ["workspace-write", "danger-full-access"],
    "workspace-write": ["danger-full-access"],
  },
  ESCALATION_TARGETS = ["workspace-write", "danger-full-access"];
export const ALLOWED_ONCE = "allowed-once",
  REJECTED = "rejected",
  CANCELLED = "cancelled",
  UNAVAILABLE = "unavailable";
export function validate_escalation_args(
  permissions?: string | null,
  justification?: string | null,
) {
  if (permissions != null && justification == null)
    throw new Error(
      "invalid escalation: sandbox_permissions requires a justification",
    );
  if (justification != null && permissions == null)
    throw new Error(
      "invalid escalation: justification is only valid together with sandbox_permissions",
    );
  if (justification != null && !justification.trim())
    throw new Error("invalid justification: expected a non-empty sentence");
}
export const sandbox_denial_marker = (mode: string) =>
  `[sandbox: file access denied under ${mode} mode]`;
export const escalation_hint_marker = (subject: string) =>
  `[sandbox: escalation available — retry this exact ${subject} once with sandbox_permissions (the narrowest wider mode that suffices) + justification; the approval prompt asks the user]`;
export async function approve_escalation(
  request: JsonObject,
  approval: {
    approver?: (payload: JsonObject) => string | Promise<string>;
    agent?: unknown;
    tool_name?: string;
    call_id?: string;
    signal?: AbortSignal;
  },
): Promise<string> {
  const mode = String(request.requested_mode || request.requestedMode || ""),
    effective = String(request.effective_mode || request.effectiveMode || ""),
    subject = String(request.subject || "command");
  if (!WIDER_MODES[effective]?.includes(mode))
    throw new Error(
      `sandbox escalation to "${mode}" is not strictly wider than this call's current "${effective}" mode`,
    );
  if (!approval.approver)
    throw new Error(
      `sandbox escalation to "${mode}" requires approval, but no approval service is composed`,
    );
  if (!approval.agent)
    throw new Error(
      `sandbox escalation to "${mode}" requires approval, but the call has no agent to route it through`,
    );
  const outcome = await approval.approver({
    ...approval,
    reason: `escalate sandbox to ${mode}: ${request.justification || ""}`,
  });
  if (outcome === ALLOWED_ONCE) return mode;
  if (outcome === REJECTED)
    throw new Error(
      `the user rejected escalating this ${subject} to "${mode}"`,
    );
  if (outcome === CANCELLED)
    throw new Error(`approval for escalating to "${mode}" was cancelled`);
  if (outcome === UNAVAILABLE)
    throw new Error(
      `sandbox escalation to "${mode}" requires approval, but no approval channel is available`,
    );
  throw new Error(`unreachable escalation outcome: ${outcome}`);
}

export const PLUGIN_NAME = "sandbox_escalation";

export const PLUGIN_VERSION = "1.0";
