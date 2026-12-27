export declare const PROTOCOL = 2;
export interface Provenance {
    kind?: string;
    capability?: string;
    instance_id?: string;
    pid?: number;
    request_id?: string;
    revision?: string;
    policy?: string;
}
export interface RpcError {
    code: number;
    message: string;
    data?: unknown;
}
export interface RpcMessage {
    jsonrpc: "2.0";
    id?: string | number | null;
    method?: string;
    params?: unknown;
    result?: unknown;
    error?: RpcError;
    kernel_epoch?: string;
    pid?: number;
    instance_id?: string;
    task_id?: string;
    request_id?: string;
    producer?: Provenance;
    depends_on?: Provenance[];
    revision?: string;
    body_ref?: string;
}
export type ConnectionRole = "admin" | "capability" | "plugin";
export interface HelloParams {
    protocol: number;
    role: ConnectionRole;
    credential: string;
    client_key?: string;
}
export interface HelloResult {
    protocol: number;
    kernel_epoch: string;
    connection_id: string;
    instance_id: string;
    pid: number;
    generation: number;
    task_id: string;
}
export interface ExecutionScope {
    pid: number;
    instanceId: string;
    taskId: string;
    requestId: string;
    kernelEpoch: string;
}
export declare function safeKey(raw: string): string;
export declare function request(id: string | number, method: string, params?: unknown): RpcMessage;
export declare function encode(message: RpcMessage): string;
export declare function decode(text: string): RpcMessage;
export declare function validate(message: RpcMessage): void;
export interface Delivery {
    file_scope?: import("../sandbox/access.js").FileScope | null;
    deadline_ms?: number | null;
    task_id?: string;
    method: string;
    call_id: string;
    params: unknown;
    options?: Record<string, unknown>;
    caller: {
        pid: number;
        instance_id: string;
        task_id: string;
        request_id: string;
    };
}
export declare function unwrap(value: unknown): unknown;
