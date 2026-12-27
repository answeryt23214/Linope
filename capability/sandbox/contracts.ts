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
  disabled?: { capability: string; reason: string }[];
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
  disabled?: Array<{ capability: string; reason: string }>;
}
export const FILE_MODES = [
  "read-only",
  "workspace-write",
  "danger-full-access",
] as const;
export type FileMode = (typeof FILE_MODES)[number];

export const [READ_ONLY, WORKSPACE_WRITE, DANGER_FULL_ACCESS] = FILE_MODES;
export type Sensitive = {
  names: string[];
  prefixes: string[];
  parts: string[];
  suffixes: string[];
};
