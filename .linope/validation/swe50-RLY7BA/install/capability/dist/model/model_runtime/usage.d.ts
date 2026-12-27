export declare function read_usage(raw: unknown): Record<string, number> | undefined;
export declare function usage_part(usage: Record<string, number> | undefined): {
    type: string;
    usage: Record<string, number>;
} | undefined;
