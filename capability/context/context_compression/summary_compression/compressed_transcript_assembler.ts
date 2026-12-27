import type { Message } from "../../types.js";
import {
  content_to_text,
  SUMMARY_END_MARKER,
  MERGED_SUMMARY_DELIMITER,
} from "./summary_text.js";
export const SUMMARY_METADATA_KEY = "_compressed_summary",
  SUMMARY_HAS_USER_KEY = "_compressed_summary_has_user_turn",
  PERSISTENCE_KEY = "_db_persisted",
  MERGED_PRIOR_HEADER =
    "[PRIOR CONTEXT — for reference only; not a new message]";
function append(content: unknown, text: string, prepend = false): unknown {
  if (Array.isArray(content)) {
    const copy = content.map((item) =>
        item && typeof item === "object" ? { ...item } : item,
      ),
      block = { type: "text", text };
    return prepend ? [block, ...copy] : [...copy, block];
  }
  const base = content_to_text(content);
  return prepend ? text + base : base + text;
}
export function assemble_compressed_transcript(
  head: Message[],
  tail: Message[],
  summary: string,
  o: {
    has_user_turn: boolean;
    strip_handoff: (m: Message) => Message | null;
    drop_stale: (m: Message) => void;
    system_note?: string;
  },
): Message[] {
  const fresh = (m: Message) => {
    const copy = { ...m };
    delete copy[PERSISTENCE_KEY];
    return copy;
  };
  const cleanHead = head.flatMap((source, i) => {
    const m = fresh(source);
    if (
      i === 0 &&
      m.role === "system" &&
      o.system_note &&
      !content_to_text(m.content).includes(o.system_note)
    ) {
      m.content = append(m.content, (m.content ? "\n\n" : "") + o.system_note);
      o.drop_stale(m);
    }
    const stripped = o.strip_handoff(m);
    return stripped ? [stripped] : [];
  });
  const cleanTail = tail.flatMap((source) => {
    const stripped = o.strip_handoff(fresh(source));
    return stripped ? [stripped] : [];
  });
  const last = cleanHead.at(-1)?.role ?? "user",
    first = cleanTail[0]?.role,
    force =
      !cleanHead.length ||
      last === "system" ||
      ![...cleanHead, ...cleanTail].some((m) => m.role === "user");
  let role =
      ["assistant", "tool"].includes(String(last)) || force
        ? "user"
        : "assistant",
    merge = false;
  if (first != null && role === first) {
    const flipped = role === "user" ? "assistant" : "user";
    if (flipped !== last && !force) role = flipped;
    else merge = true;
  }
  const sources = [...head, ...tail].flatMap((row) => {
    const source = row.sources ?? row.depends_on ?? row.producer;
    return source === undefined ? [] : [source];
  });
  const metadata = {
      [SUMMARY_METADATA_KEY]: true,
      [SUMMARY_HAS_USER_KEY]: o.has_user_turn,
      ...(sources.length ? { sources } : {}),
    },
    result = cleanHead;
  if (!merge)
    result.push({
      role,
      content: summary + "\n\n" + SUMMARY_END_MARKER,
      ...metadata,
    });
  cleanTail.forEach((m, i) => {
    if (merge && i === 0) {
      m.content =
        force && role === "user"
          ? append(
              m.content,
              summary + "\n\n" + SUMMARY_END_MARKER + "\n\n",
              true,
            )
          : append(
              append(
                m.content,
                "\n\n" +
                  MERGED_SUMMARY_DELIMITER +
                  "\n\n" +
                  summary +
                  "\n\n" +
                  SUMMARY_END_MARKER,
              ),
              MERGED_PRIOR_HEADER + "\n",
              true,
            );
      Object.assign(m, metadata);
      o.drop_stale(m);
      merge = false;
    }
    result.push(m);
  });
  for (const m of result) delete m[PERSISTENCE_KEY];
  return result;
}
