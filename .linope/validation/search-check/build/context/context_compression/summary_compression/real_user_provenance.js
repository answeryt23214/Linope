export const NO_USER_TASK_SENTINEL = "None. This session contains no user-authored turns.", HISTORICAL_TASK_HEADING = "## Historical Task Snapshot";
export function transcript_has_real_user(messages, o) {
    return messages.some((m) => m.role === "user" && !o.is_synthetic_user(m));
}
export function validate_summary_provenance(summary, o) {
    if (o.has_user_turn)
        return;
    const match = /^## Historical Task Snapshot\s*\n(.*?)(?=\n##\s|(?![\s\S]))/ms.exec(summary), snapshot = match?.[1].trim() || "";
    if (snapshot !== NO_USER_TASK_SENTINEL || /\bUser\s+asked\s*:/i.test(summary))
        throw new Error("summary invented user attribution");
}
