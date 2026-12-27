export const HEADING = "## Historical Task Snapshot";
export function latest_task_snapshot(messages, o) {
    for (let i = messages.length - 1; i >= 0; i--) {
        const m = messages[i];
        if (m.role !== "user" || !o.is_real_user(m))
            continue;
        let text = o
            .redactor(o.content_text(m.content))
            .trim()
            .replace(/\s+/g, " ");
        if (!text)
            continue;
        const maximum = o.max_chars ?? 1400;
        if (text.length > maximum)
            text =
                text.slice(0, Math.max(maximum - 15, 0)).trimEnd() + " ...[truncated]";
        return `User asked (deterministic, from compacted turns): ${JSON.stringify(text)}\nHistorical only; newer protected-tail messages win.`;
    }
    return null;
}
export function ground_latest_task(summary, messages, o) {
    const snapshot = latest_task_snapshot(messages, o);
    if (!snapshot)
        return summary;
    const replacement = `${HEADING}\n${snapshot}\n\n`, regex = /^## Historical Task Snapshot\s*\n.*?(?=^##\s|(?![\s\S]))/ms;
    return (regex.test(summary)
        ? summary.replace(regex, () => replacement)
        : replacement + summary).trim();
}
