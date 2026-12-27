import type { Message } from "../../types.js";
import {
  SUMMARY_END_MARKER,
  MERGED_SUMMARY_DELIMITER,
} from "./summary_text.js";
import {
  MERGED_PRIOR_HEADER,
  SUMMARY_METADATA_KEY,
  SUMMARY_HAS_USER_KEY,
} from "./compressed_transcript_assembler.js";
interface Options {
  classify_content: (v: unknown) => string | null;
  strip_summary: (s: string) => string;
  content_text: (v: unknown) => string;
}
export function find_handoffs(
  messages: Message[],
  start: number,
  end: number,
  o: Options,
): [number, string][] {
  const hits: [number, string][] = [];
  for (let i = Math.max(start, 0); i < Math.min(end, messages.length); i++) {
    const m = messages[i];
    if (m[SUMMARY_METADATA_KEY] || o.classify_content(m.content))
      hits.push([i, o.strip_summary(o.content_text(m.content))]);
  }
  return hits;
}
export function strip_handoff_message(
  message: Message,
  o: Pick<Options, "classify_content">,
): Message | null {
  const content = message.content;
  if (!message[SUMMARY_METADATA_KEY] && !o.classify_content(content))
    return { ...message };
  const clean = (content: unknown) => {
    const result: Message = { ...message, content };
    delete result[SUMMARY_METADATA_KEY];
    delete result[SUMMARY_HAS_USER_KEY];
    return result;
  };
  if (typeof content === "string") {
    const split = content.indexOf(MERGED_SUMMARY_DELIMITER);
    if (split >= 0) {
      let prior = content.slice(0, split).trim();
      if (prior.startsWith(MERGED_PRIOR_HEADER))
        prior = prior.slice(MERGED_PRIOR_HEADER.length).trimStart();
      if (prior) return clean(prior);
    }
    const marker = content.indexOf(SUMMARY_END_MARKER);
    if (marker >= 0) {
      const remainder = content
        .slice(marker + SUMMARY_END_MARKER.length)
        .trimStart();
      if (remainder) return clean(remainder);
    }
    return null;
  }
  if (Array.isArray(content)) {
    const before: unknown[] = [];
    let found = false;
    for (const item of content) {
      const text = typeof item === "string" ? item : item?.text;
      if (typeof text === "string" && text.includes(MERGED_SUMMARY_DELIMITER)) {
        const leading = text.slice(0, text.indexOf(MERGED_SUMMARY_DELIMITER));
        if (leading.trim())
          before.push(
            typeof item === "string" ? leading : { ...item, text: leading },
          );
        found = true;
        break;
      }
      before.push(item && typeof item === "object" ? { ...item } : item);
    }
    if (found && before.length) {
      const first = before[0],
        text =
          typeof first === "string"
            ? first
            : (first as { text?: unknown })?.text;
      if (
        typeof text === "string" &&
        text.trimStart().startsWith(MERGED_PRIOR_HEADER)
      ) {
        const stripped = text
          .trimStart()
          .slice(MERGED_PRIOR_HEADER.length)
          .trimStart();
        if (stripped)
          before[0] =
            typeof first === "string"
              ? stripped
              : { ...(first as object), text: stripped };
        else before.shift();
      }
      if (before.length) return clean(before);
    }
  }
  return null;
}
export function rehydrate_handoffs(
  messages: Message[],
  o: Options & { start: number; end: number; real_user_present: boolean },
) {
  const hits = find_handoffs(messages, o.start, o.end, o),
    bodies = hits.map(([, body]) => body).filter(Boolean),
    newest = hits.length ? messages[hits.at(-1)![0]] : {},
    provenance = newest[SUMMARY_HAS_USER_KEY];
  return {
    hits,
    indices: new Set(hits.map(([i]) => i)),
    previous_summary: bodies.join("\n\n") || null,
    has_user_turn: o.real_user_present
      ? true
      : typeof provenance === "boolean"
        ? provenance
        : !bodies.some((body) =>
            body.includes(
              "None. This session contains no user-authored turns.",
            ),
          ),
  };
}
