import { randomUUID } from "node:crypto";
import { SandboxFileAccess, type FileScope } from "../sandbox/access.js";
import type { CapabilityContext, JsonObject, ToolSchema } from "../types.js";
import type { KernelClient } from "./client.js";
import { bindExecution } from "./context.js";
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
  handles: Record<
    string,
    { handle: string; kind: string; operations: string[] }
  >;
}

export function bindDependencies(
  client: KernelClient,
  bound: BoundCall,
  signal?: AbortSignal,
): CapabilityContext {
  const execution = bindExecution({
    pid: bound.pid,
    instanceId: bound.instanceId,
    taskId: bound.taskId,
    requestId: bound.requestId,
    kernelEpoch: bound.kernelEpoch,
  });
  const call = (method: string, params: unknown) => {
    signal?.throwIfAborted();
    if (bound.deadlineMs === undefined) return client.call(method, params);
    const remaining = bound.deadlineMs - Date.now();
    if (remaining <= 0) throw new Error("Request expired");
    return client.call(method, params, remaining);
  };
  const authorize = (alias: string, operation: string) => {
    signal?.throwIfAborted();
    const grant = bound.handles[alias];
    if (!grant?.operations.includes(operation))
      throw new Error("Operation is not authorized: " + operation);
    return grant;
  };
  const operate = (alias: string, operation: string, args: JsonObject) => {
    const grant = authorize(alias, operation);
    return call("resource.operate", {
      request_id: bound.requestId,
      handle: grant.handle,
      operation,
      arguments: args,
    });
  };
  const runModel = (body: unknown) => operate("model", "call", { body });
  return {
    cwd: bound.workspace,
    systemPrompt: bound.prompt,
    progress: (notice) => {
      if (notice.kind === "diagnostic") {
        client.notifyDiagnostic({
          request_id: bound.requestId,
          notice,
        });
        return;
      }
      client.notify("process.progress", {
        request_id: bound.requestId,
        notice,
      });
    },
    owner: { pid: bound.pid, instanceId: bound.instanceId },
    execution,
    reads: [],
    outputs: [],
    signal,
    files:
      bound.workspace && bound.fileScope && bound.requestId
        ? SandboxFileAccess.granted(
            bound.workspace,
            bound.fileScope,
            (operation) => {
              signal?.throwIfAborted();
              if (
                bound.deadlineMs !== undefined &&
                Date.now() >= bound.deadlineMs
              )
                throw new Error("Request expired");
              const grant = bound.handles.workspace;
              if (
                grant?.kind !== "file" ||
                !grant.operations.includes(operation) ||
                !bound.fileScope?.operations.includes(operation)
              )
                throw new Error("Operation is not authorized: " + operation);
            },
          )
        : undefined,
    secrets: {
      resolve: async (name) => {
        const value = (await operate("secrets", "resolve", { name })) as {
          value?: string;
        };
        return String(value.value ?? "");
      },
    },
    memory: {
      read: async (selector) => {
        const page = await operate("memory", "read", {
          selector: selector ?? "",
        });
        const memory = page as Record<string, unknown>;
        const system = [bound.prompt, memory.system]
          .filter((part) => typeof part === "string" && part.length > 0)
          .join("\n\n");
        return { ...memory, system };
      },
    },
    model: bound.handles.model ? { run: runModel } : undefined,
    rpc: {
      call: async (method, params, callSignal) => {
        callSignal?.throwIfAborted();
        const result = await call(method, {
          ...params,
          request_id: bound.requestId,
        });
        callSignal?.throwIfAborted();
        return {
          jsonrpc: "2.0" as const,
          result,
          producer: {
            kind: "plugin",
            capability: String(params.capability ?? bound.instanceId),
            instance_id: bound.instanceId,
            request_id: bound.requestId,
          },
          depends_on: params.capability
            ? [{ kind: "plugin", capability: String(params.capability) }]
            : [],
        };
      },
    },
    tools: {
      list: () => structuredClone(bound.tools ?? []),
      call: async (pid, name, body, callSignal) => {
        callSignal?.throwIfAborted();
        authorize("tools", "call");
        if (!Number.isSafeInteger(pid) || pid < 1)
          throw new Error("Missing or invalid tool PID");
        const target = (await call("process.resolve", { pid, name, body })) as {
          instance_id: string;
          capability: string;
          multiple: boolean;
        };
        callSignal?.throwIfAborted();
        const input = target.multiple ? { name, arguments: body } : body;
        const result = await call("command.execute", {
          argv: ["load", "tool", String(pid), "--", JSON.stringify(input)],
          request_id: randomUUID(),
          parent_request_id: bound.requestId,
          expected_epoch: bound.kernelEpoch,
          expected_instance_id: target.instance_id,
        });
        callSignal?.throwIfAborted();
        return {
          jsonrpc: "2.0" as const,
          result,
          tool_call_id: body.tool_call_id,
          producer: {
            kind: "plugin",
            capability: target.capability,
            request_id: bound.requestId,
          },
          depends_on: [{ kind: "plugin", capability: target.capability }],
        };
      },
    },
    askUser: async (questions) => {
      const asked = (await call("kernel.ask", {
        questions,
        request_id: bound.requestId,
      })) as {
        id: string;
      };
      for (;;) {
        signal?.throwIfAborted();
        const polled = (await call("kernel.pollAnswer", {
          id: asked.id,
        })) as {
          ready?: boolean;
          value?: { answers?: unknown[] };
        };
        if (polled.ready) return { answers: polled.value?.answers ?? [] };
        await new Promise((resolve) => setTimeout(resolve, 30));
      }
    },
    terminal: {
      authorize(operation) {
        if (authorize("terminal", operation).kind !== "terminal")
          throw new Error("Invalid terminal grant");
      },
      call: (action, body) =>
        operate(
          "terminal",
          action.replace("terminal_", ""),
          body,
        ) as Promise<JsonObject>,
    },
  };
}

export type { ExecutionScope };
