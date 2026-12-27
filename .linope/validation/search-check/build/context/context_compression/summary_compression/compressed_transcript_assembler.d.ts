import type { Message } from "../../types.js";
export declare const SUMMARY_METADATA_KEY = "_compressed_summary", SUMMARY_HAS_USER_KEY = "_compressed_summary_has_user_turn", PERSISTENCE_KEY = "_db_persisted", MERGED_PRIOR_HEADER = "[PRIOR CONTEXT \u2014 for reference only; not a new message]";
export declare function assemble_compressed_transcript(head: Message[], tail: Message[], summary: string, o: {
    has_user_turn: boolean;
    strip_handoff: (m: Message) => Message | null;
    drop_stale: (m: Message) => void;
    system_note?: string;
}): Message[];
