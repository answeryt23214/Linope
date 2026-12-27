import { calls, callId } from "./common.js";
export function sanitize_tool_pairs(messages) {
    const call_ids = new Set(), result_ids = new Set();
    for (const m of messages) {
        if (m.role === "assistant")
            for (const call of calls(m)) {
                const id = callId(call);
                if (id)
                    call_ids.add(id);
            }
        else if (m.role === "tool" && m.tool_call_id)
            result_ids.add(String(m.tool_call_id));
    }
    const orphans = new Set([...result_ids].filter((id) => !call_ids.has(id))), missing = new Set([...call_ids].filter((id) => !result_ids.has(id)));
    if (!orphans.size && !missing.size)
        return messages;
    return messages.flatMap((m) => {
        if (m.role === "tool" && orphans.has(String(m.tool_call_id || "")))
            return [];
        if (m.role !== "assistant" || !calls(m).length)
            return [m];
        const kept = calls(m).filter((c) => !missing.has(callId(c)));
        if (kept.length === calls(m).length)
            return [m];
        const replacement = { ...m };
        if (kept.length)
            replacement.tool_calls = kept;
        else {
            delete replacement.tool_calls;
            if (!replacement.content ||
                (typeof replacement.content === "string" && !replacement.content.trim()))
                replacement.content = "(tool call removed)";
        }
        return [replacement];
    });
}
