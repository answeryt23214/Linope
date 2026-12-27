/** Explicit business dependencies. This package owns no kernel or frontend transport. */
export type JsonObject = Record<string, unknown>;
export type ResourceKind = "tool" | "memory" | "sandbox" | "network" | "message" | "file" | "secret" | "model" | "process" | "terminal";
export type CallKind = "tool" | "message" | "model" | "sandbox";
export interface ToolSchema {
    name: string;
    description: string;
    parameters: JsonObject;
}
export interface ResourceClaim {
    kind: string;
    identity: JsonObject;
    call_params: JsonObject;
}
export interface ProcessDeclaration {
    capability: string;
    resources: ResourceClaim[];
    settings: JsonObject;
}
export interface CommandResult {
    exitCode: number;
    stdout: string;
    stderr: string;
}
export interface ExecutionScope {
    pid: number;
    instanceId: string;
    taskId: string;
    requestId: string;
    kernelEpoch: string;
}
export interface CapabilityContext {
    systemPrompt?: string;
    cwd?: string;
    signal?: AbortSignal;
    owner?: {
        pid: number;
        instanceId: string;
    };
    execution?: ExecutionScope;
    reads?: JsonObject[];
    outputs?: unknown[];
    files?: {
        resolve(path: string, write: boolean, base?: string): string | Promise<string>;
        read?(path: string, base?: string, purpose?: "search"): Promise<string | Uint8Array>;
        write?(path: string, data: string, base?: string): Promise<void>;
        list?(path: string, base?: string, purpose?: "search"): Promise<string[]>;
        stat?(path: string, base?: string, purpose?: "search"): Promise<JsonObject>;
        mkdir?(path: string, base?: string): Promise<void>;
    };
    secrets?: {
        resolve(name: string): string | Promise<string>;
    };
    commands?: {
        run(argv: string[], options: {
            cwd: string;
            timeoutMs: number;
            signal?: AbortSignal;
        }): Promise<CommandResult>;
        prepare?(argv: string[], cwd: string): Promise<{
            argv: string[];
            cwd: string;
            env: NodeJS.ProcessEnv;
        }>;
    };
    model?: {
        run(body: unknown, options?: JsonObject): Promise<unknown>;
    };
    memory?: {
        read(selector?: string): Promise<unknown>;
    };
    tools?: {
        list(): ToolSchema[];
        call(name: string, body: JsonObject, signal?: AbortSignal): Promise<unknown>;
    };
    rpc?: {
        call(method: string, params: JsonObject, signal?: AbortSignal): Promise<unknown>;
    };
    disabled?: Record<string, string>;
    links?: Array<{
        name?: string;
        capability?: string;
        method: string;
        params?: JsonObject;
        handle?: string;
    }>;
    askUser?: (questions: JsonObject[]) => Promise<{
        answers: unknown[];
    }>;
    terminal?: {
        call(action: string, body: JsonObject, signal?: AbortSignal): Promise<JsonObject>;
    };
    progress?: (notice: JsonObject) => void;
}
export interface Capability {
    name: string;
    schemas: ToolSchema[];
    load(kind: string, body: unknown, callParams?: JsonObject, context?: CapabilityContext): Promise<unknown>;
}
export declare class DependencyUnavailable extends Error {
    readonly code = "DEPENDENCY_UNAVAILABLE";
    constructor(name: string);
}
export declare function object(value: unknown): JsonObject;
export declare function errorText(error: unknown): string;
export declare function ok(fields: JsonObject): string;
export declare function failure(error: unknown): string;
