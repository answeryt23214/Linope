import type { RangePolicy, RangeResource, Review } from "./contracts.js";
export type PolicyInput = Review;
export declare function resolveRange(input: Review): RangePolicy;
export declare function load(kind: string, body: unknown): Promise<{
    base_version: number | undefined;
    subject: import("./contracts.js").PolicySubject | undefined;
    id: string;
    version: number;
    resources: RangeResource[];
    disabled?: {
        capability: string;
        reason: string;
    }[];
}>;
export declare const PLUGIN_NAME = "sandbox_policy";
export declare const PLUGIN_VERSION = "1.0";
