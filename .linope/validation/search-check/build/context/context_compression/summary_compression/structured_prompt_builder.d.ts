export declare function build_structured_prompt(serialized_turns: string, summary_budget: number, o?: {
    previous_summary?: string | null;
    focus_topic?: string | null;
    memory_context?: unknown;
    has_user_turn?: boolean;
    current_date?: string | null;
}): string;
