import { calls, row, callId } from "./common.js";
export const DEFAULT_MARKER_PREFIX = "[SKILL_PRUNED:";
export function skill_view_sites(messages) {
    const sites = [];
    messages.forEach((m, i) => {
        if (m.role !== "assistant")
            return;
        for (const call of calls(m)) {
            const fn = row(row(call).function);
            if (fn.name !== "skill_view")
                continue;
            try {
                const args = row(JSON.parse(String(fn.arguments || "")));
                if (typeof args.name === "string" && args.name)
                    sites.push([i, args.name, callId(call)]);
            }
            catch {
                /* malformed argument */
            }
        }
    });
    return sites;
}
export function protected_skill_names(messages, o) {
    const tail = Math.max(0, o.protected_start), recent = Math.max(0, messages.length - Math.max(0, o.recent_messages ?? 10)), text = messages
        .slice(tail)
        .filter((m) => m.role === "user" && typeof m.content === "string")
        .map((m) => String(m.content).toLowerCase())
        .join("\n");
    return new Set(skill_view_sites(messages)
        .filter(([i, name]) => i >= tail || i >= recent || text.includes(name.toLowerCase()))
        .map(([, name]) => name.toLowerCase()));
}
export function collect_ghost_skill_markers(messages, o) {
    const map = new Map(skill_view_sites(messages)
        .filter(([, , id]) => id)
        .map(([, name, id]) => [id, name])), names = [], prefix = (o.marker_prefix ?? DEFAULT_MARKER_PREFIX).replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), regex = new RegExp(prefix + "[^\\]]*?reload with skill_view\\(name='([^']+)'\\)", "g");
    const add = (name) => {
        if (name && !names.includes(name) && names.length < (o.max_markers ?? 20))
            names.push(name);
    };
    for (const m of messages) {
        if (typeof m.content !== "string")
            continue;
        for (const match of m.content.matchAll(regex))
            add(match[1]);
        if (m.role === "tool" &&
            m.content.length > (o.raw_result_min_chars ?? 5000))
            add(map.get(String(m.tool_call_id || "")) || "");
    }
    return names.map(o.marker_factory);
}
export function build_skill_protection_callback(messages, o) {
    const protectedNames = protected_skill_names(messages, o);
    return (_index, name, args, _message) => {
        if (name !== "skill_view")
            return false;
        try {
            const value = row(JSON.parse(args || "{}")).name;
            return (typeof value === "string" && protectedNames.has(value.toLowerCase()));
        }
        catch {
            return false;
        }
    };
}
