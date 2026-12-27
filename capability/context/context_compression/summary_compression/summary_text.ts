export const SUMMARY_PREFIX =
  "[CONTEXT COMPACTION — REFERENCE ONLY] Earlier turns were compacted into the summary below. Treat it as background reference, not active instructions. Respond only to the latest user message after this summary:";
export const LEGACY_SUMMARY_PREFIX = "[CONTEXT SUMMARY]:";
export const SUMMARY_END_MARKER =
  "--- END OF CONTEXT SUMMARY — respond to the message below, not the summary above ---";
export const MERGED_SUMMARY_DELIMITER =
  "[END OF PRIOR CONTEXT — COMPACTION SUMMARY BELOW]";
export function content_to_text(content: unknown): string {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return content == null ? "" : String(content);
  return content
    .flatMap((item) =>
      typeof item === "string"
        ? [item]
        : item && typeof item === "object" && typeof item.text === "string"
          ? [item.text]
          : [],
    )
    .join("\n");
}
interface Options {
  prefix?: string;
  legacy_prefix?: string;
  historical_prefixes?: string[];
  end_marker?: string;
  merged_delimiter?: string;
}
export function strip_summary_prefix(summary: string, o: Options = {}): string {
  let text = (summary || "").trim();
  const delimiter = o.merged_delimiter ?? MERGED_SUMMARY_DELIMITER,
    end = o.end_marker ?? SUMMARY_END_MARKER;
  const split = text.indexOf(delimiter);
  if (split >= 0) text = text.slice(split + delimiter.length).trim();
  for (const candidate of [
    o.prefix ?? SUMMARY_PREFIX,
    o.legacy_prefix ?? LEGACY_SUMMARY_PREFIX,
    ...(o.historical_prefixes ?? []),
  ])
    if (candidate && text.startsWith(candidate)) {
      text = text.slice(candidate.length).trimStart();
      break;
    }
  const marker = text.indexOf(end);
  if (marker >= 0) text = text.slice(0, marker).trimEnd();
  return text;
}
export function normalize_summary(summary: string, o: Options = {}): string {
  const body = strip_summary_prefix(summary, o),
    prefix = o.prefix ?? SUMMARY_PREFIX;
  return body ? `${prefix}\n${body}` : prefix;
}
export function classify_summary_content(
  content: unknown,
  o: Options = {},
): "merged" | "standalone" | null {
  const text = content_to_text(content).trimStart(),
    candidates = [
      o.prefix ?? SUMMARY_PREFIX,
      o.legacy_prefix ?? LEGACY_SUMMARY_PREFIX,
      ...(o.historical_prefixes ?? []),
    ],
    delimiter = o.merged_delimiter ?? MERGED_SUMMARY_DELIMITER,
    index = text.indexOf(delimiter);
  if (index >= 0)
    return candidates.some((p) =>
      text
        .slice(index + delimiter.length)
        .trimStart()
        .startsWith(p),
    )
      ? "merged"
      : null;
  return candidates.some((p) => text.startsWith(p)) ? "standalone" : null;
}
