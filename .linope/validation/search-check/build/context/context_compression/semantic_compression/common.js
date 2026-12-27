export const row = (value) => value && typeof value === "object" && !Array.isArray(value)
    ? value
    : {};
export const calls = (message) => Array.isArray(message.tool_calls) ? message.tool_calls : [];
export const callId = (value) => String(row(value).call_id || row(value).id || "");
export function callMap(messages) {
    const result = new Map();
    for (const message of messages)
        for (const c of calls(message)) {
            const fn = row(row(c).function), id = callId(c);
            if (id)
                result.set(id, [
                    String(fn.name || "unknown"),
                    String(fn.arguments || ""),
                ]);
        }
    return result;
}
