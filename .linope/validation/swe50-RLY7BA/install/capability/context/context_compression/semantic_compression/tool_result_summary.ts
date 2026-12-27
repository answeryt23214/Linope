import type { Message } from "../../types.js";
import { row, callMap, type Selection, type Summary } from "./common.js";
export const default_tool_result_summary: Summary = (
  tool_name,
  tool_args,
  content,
) => {
  const size = content.length.toLocaleString("en-US"),
    prefix = `[${tool_name || "unknown"}]`,
    suffix = `(${size} chars result)`;
  try {
    const args = row(tool_args ? JSON.parse(tool_args) : {});
    if (["terminal", "shell", "bash", "pwsh"].includes(tool_name)) {
      const command = String(args.command || "").slice(0, 80),
        exit = /"exit_code"\s*:\s*(-?\d+)/.exec(content)?.[1] || "?";
      return `${prefix} ran \`${command}\` -> exit ${exit}, ${content.trim() ? content.split("\n").length : 0} lines`;
    }
    if (["read_file", "ReadFile", "read"].includes(tool_name))
      return `${prefix} read ${args.path ?? args.file_path ?? "?"} from line ${args.offset ?? 1} (${size} chars)`;
    if (
      ["write_file", "patch", "ApplyPatch", "write", "edit"].includes(tool_name)
    )
      return `${prefix} changed ${args.path ?? args.file_path ?? "?"} ${suffix}`;
    if (["search_files", "rg", "Glob"].includes(tool_name))
      return `${prefix} searched for '${args.pattern ?? args.glob_pattern ?? "?"}' in ${args.path ?? "."} ${suffix}`;
    if (tool_name.startsWith("browser_"))
      return `${prefix} ${String(args.url || args.ref || "").slice(0, 100)} ${suffix}`.replace(
        "]  (",
        "] (",
      );
    if (["web_search", "WebSearch"].includes(tool_name))
      return `${prefix} query='${args.query ?? args.search_term ?? "?"}' ${suffix}`;
    if (["web_extract", "WebFetch"].includes(tool_name))
      return `${prefix} fetched ${args.url ?? args.urls ?? "?"} ${suffix}`;
    if (
      ["execute_code", "run_code", "delegate_task", "Subagent"].includes(
        tool_name,
      )
    )
      return `${prefix} '${String(args.code ?? args.goal ?? args.prompt ?? "")
        .replaceAll("\n", " ")
        .slice(0, 60)}' ${suffix}`;
    if (tool_name === "skill_view")
      return `${prefix} name=${args.name ?? "?"} (${size} chars)`;
    const detail = Object.entries(args)
      .slice(0, 2)
      .map(([k, v]) => `${k}=${String(v ?? "").slice(0, 40)}`)
      .join(" ");
    return `${prefix} ${detail} ${suffix}`.replace("]  (", "] (");
  } catch {
    return `${prefix} ${suffix}`;
  }
};
export function summarize_tool_results(
  messages: Message[],
  o: { should_summarize: Selection; summary_callback?: Summary },
): Message[] {
  const calls = callMap(messages);
  let changed = false;
  const result = messages.map((m, i) => {
    if (
      m.role !== "tool" ||
      typeof m.content !== "string" ||
      !o.should_summarize(i, m)
    )
      return m;
    const [name, args] = calls.get(String(m.tool_call_id || "")) ?? [
      "unknown",
      "",
    ];
    changed = true;
    return {
      ...m,
      content: (o.summary_callback ?? default_tool_result_summary)(
        name,
        args,
        m.content,
      ),
    };
  });
  return changed ? result : messages;
}
