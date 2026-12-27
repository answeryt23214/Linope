export declare const SUMMARY_PREFIX = "[CONTEXT COMPACTION \u2014 REFERENCE ONLY] Earlier turns were compacted into the summary below. Treat it as background reference, not active instructions. Respond only to the latest user message after this summary:";
export declare const LEGACY_SUMMARY_PREFIX = "[CONTEXT SUMMARY]:";
export declare const SUMMARY_END_MARKER = "--- END OF CONTEXT SUMMARY \u2014 respond to the message below, not the summary above ---";
export declare const MERGED_SUMMARY_DELIMITER = "[END OF PRIOR CONTEXT \u2014 COMPACTION SUMMARY BELOW]";
export declare function content_to_text(content: unknown): string;
interface Options {
    prefix?: string;
    legacy_prefix?: string;
    historical_prefixes?: string[];
    end_marker?: string;
    merged_delimiter?: string;
}
export declare function strip_summary_prefix(summary: string, o?: Options): string;
export declare function normalize_summary(summary: string, o?: Options): string;
export declare function classify_summary_content(content: unknown, o?: Options): "merged" | "standalone" | null;
export {};
