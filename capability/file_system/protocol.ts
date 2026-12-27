export const PROTOCOL = 2;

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

export function safeKey(raw: string): string {
  const out = raw.replace(/[^A-Za-z0-9_-]/g, "_").slice(0, 120);
  return out || "unnamed";
}

export function request(
  id: string | number,
  method: string,
  params: unknown = {},
): RpcMessage {
  return { jsonrpc: "2.0", id, method, params };
}

export function encode(message: RpcMessage): string {
  return JSON.stringify(message);
}

export function decode(text: string): RpcMessage {
  let message: RpcMessage;
  try {
    message = JSON.parse(text) as RpcMessage;
  } catch (error) {
    throw new Error(
      `Damaged message: ${error instanceof Error ? error.message : String(error)}`,
    );
  }
  if (message.jsonrpc !== "2.0")
    throw new Error("JSON-RPC version must be 2.0");
  validate(message);
  return message;
}

export function validate(message: RpcMessage): void {
  if (message.jsonrpc !== "2.0")
    throw new Error("JSON-RPC version must be 2.0");
  if (message.result !== undefined && message.error !== undefined)
    throw new Error("result and error are mutually exclusive");
  if (
    message.method &&
    (message.result !== undefined || message.error !== undefined)
  )
    throw new Error("a request cannot include result or error");
  if (
    !message.method &&
    message.id !== undefined &&
    message.result === undefined &&
    message.error === undefined
  )
    throw new Error("a response needs result or error");
}

export interface Delivery {
  deadline_ms?: number | null;
  file_scope?: import("../sandbox/access.js").FileScope | null;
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
export function unwrap(value: unknown): unknown {
  const answer = value as {
    completed?: boolean;
    cancelled?: boolean;
    error?: string;
    result?: unknown;
  };
  if (answer?.cancelled) throw new Error("Cancelled");
  if (!answer?.completed)
    throw new Error(answer?.error || "Capability did not complete");
  return answer.result;
}
