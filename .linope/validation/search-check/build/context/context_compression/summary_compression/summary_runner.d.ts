export declare function run_summary_generation(prompt: string, o: {
    llm: (prompt: string) => unknown | Promise<unknown>;
    response_text: (response: unknown) => string;
    think_stripper: (text: string) => string;
    redactor: (text: string) => string;
    normalize_summary: (text: string) => string;
    ground_summary?: (text: string) => string;
    validate_summary?: (text: string) => void;
}): Promise<{
    ok: boolean;
    summary: string;
    body: string;
    response: unknown;
    error: null;
    error_type: null;
    sources: {} | null;
    producer: {
        kind: string;
    };
} | {
    ok: boolean;
    summary: null;
    body: null;
    response: null;
    error: string;
    error_type: string;
    sources?: undefined;
    producer?: undefined;
}>;
