/** Explicit business dependencies. This package owns no kernel or frontend transport. */
export type JsonObject = Record<string, unknown>;
export type ResourceKind =
  | "tool"
  | "memory"
  | "sandbox"
  | "network"
  | "message"
  | "file"
  | "secret"
  | "model"
  | "process"
  | "terminal";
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
  owner?: { pid: number; instanceId: string };
  execution?: ExecutionScope;
  reads?: JsonObject[];
  outputs?: unknown[];
  files?: import("./sandbox/access.js").SandboxFileAccess;
  secrets?: { resolve(name: string): string | Promise<string> };
  commands?: {
    run(
      argv: string[],
      options: { cwd: string; timeoutMs: number | null; signal?: AbortSignal },
    ): Promise<CommandResult>;
    prepare?(
      argv: string[],
      cwd: string,
    ): Promise<{ argv: string[]; cwd: string; env: NodeJS.ProcessEnv }>;
  };
  model?: { run(body: unknown, options?: JsonObject): Promise<unknown> };
  memory?: { read(selector?: string): Promise<unknown> };
  tools?: {
    list(): ToolSchema[];
    call(
      pid: number,
      name: string,
      body: JsonObject,
      signal?: AbortSignal,
    ): Promise<unknown>;
  };
  rpc?: {
    call(
      method: string,
      params: JsonObject,
      signal?: AbortSignal,
    ): Promise<unknown>;
  };
  disabled?: Record<string, string>;
  links?: Array<{
    name?: string;
    capability?: string;
    method: string;
    params?: JsonObject;
    handle?: string;
  }>;
  askUser?: (questions: JsonObject[]) => Promise<{ answers: unknown[] }>;
  terminal?: {
    authorize?(operation: string): void;
    call(
      action: string,
      body: JsonObject,
      signal?: AbortSignal,
    ): Promise<JsonObject>;
  };
  progress?: (notice: JsonObject) => void;
}
export interface Capability {
  name: string;
  schemas: ToolSchema[];
  dispose?(): void | Promise<void>;
  load(
    kind: string,
    body: unknown,
    callParams?: JsonObject,
    context?: CapabilityContext,
  ): Promise<unknown>;
}
export class DependencyUnavailable extends Error {
  readonly code = "DEPENDENCY_UNAVAILABLE";
  constructor(name: string) {
    super(`Required capability dependency is unavailable: ${name}`);
    this.name = "DependencyUnavailable";
  }
}
export function object(value: unknown): JsonObject {
  if (!value || typeof value !== "object" || Array.isArray(value))
    throw new TypeError("Expected an object");
  return value as JsonObject;
}
export function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
export function ok(fields: JsonObject): string {
  return JSON.stringify({ success: true, ...fields });
}
export function failure(error: unknown): string {
  return JSON.stringify({ success: false, error: errorText(error) });
}
