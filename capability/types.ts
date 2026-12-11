/** Explicit business dependencies. This package owns no kernel or frontend transport. */
export type JsonObject = Record<string, unknown>;
export type ResourceKind =
  "tool" | "memory" | "sandbox" | "network" | "message";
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
export interface CapabilityContext {
  cwd?: string;
  signal?: AbortSignal;
  files?: {
    resolve(
      path: string,
      write: boolean,
      base?: string,
    ): string | Promise<string>;
  };
  secrets?: { resolve(name: string): string | Promise<string> };
  commands?: {
    run(
      argv: string[],
      options: { cwd: string; timeoutMs: number; signal?: AbortSignal },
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
      name: string,
      body: JsonObject,
      signal?: AbortSignal,
    ): Promise<unknown>;
  };
  askUser?: (questions: JsonObject[]) => Promise<{ answers: unknown[] }>;
  terminal?: {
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
