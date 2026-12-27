import { type FileScope } from "../sandbox/access.js";
import type { CapabilityContext, ToolSchema } from "../types.js";
import type { KernelClient } from "./client.js";
import type { ExecutionScope } from "./protocol.js";
export interface BoundCall {
    deadlineMs?: number;
    instanceId: string;
    pid: number;
    generation: number;
    taskId: string;
    requestId: string;
    kernelEpoch: string;
    tools?: ToolSchema[];
    workspace?: string;
    fileScope?: FileScope | null;
    prompt?: string;
    handles: Record<string, {
        handle: string;
        kind: string;
        operations: string[];
    }>;
}
export declare function bindDependencies(client: KernelClient, bound: BoundCall, signal?: AbortSignal): CapabilityContext;
export type { ExecutionScope };
