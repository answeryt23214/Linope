export interface RangeResource {
    kind: string;
    alias?: string;
    operations?: string[];
    share?: boolean;
    constraints?: Record<string, unknown>;
}
export interface RangePolicy {
    id: string;
    version: number;
    resources: RangeResource[];
    disabled?: {
        capability: string;
        reason: string;
    }[];
}
export type ResourceRequest = Omit<RangeResource, "operations"> & {
    operations?: string[];
};
export interface PolicySubject {
    capability: string;
    instance_id?: string;
}
export interface Review {
    subject?: PolicySubject;
    request: ResourceRequest[];
    ceiling?: RangePolicy;
    workspace?: string;
    mode?: string;
    base_version?: number;
    disabled?: Array<{
        capability: string;
        reason: string;
    }>;
}
export declare const FILE_MODES: readonly ["read-only", "workspace-write", "danger-full-access"];
export type FileMode = (typeof FILE_MODES)[number];
export declare const READ_ONLY: "read-only", WORKSPACE_WRITE: "workspace-write", DANGER_FULL_ACCESS: "danger-full-access";
export type Sensitive = {
    names: string[];
    prefixes: string[];
    parts: string[];
    suffixes: string[];
};
