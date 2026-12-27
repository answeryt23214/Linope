import {
  bindDependencies,
  type BoundCall,
} from "./file_system/dependencies.js";
import type { KernelClient } from "./file_system/client.js";
import type { HelloResult, Delivery } from "./file_system/protocol.js";
import { load_card } from "./model/catalog.js";
import { declaration_from_card } from "./model/model_provider/card_profile.js";
import { bindPrivateConfig } from "./lp.js";
import type {
  Capability,
  CapabilityContext,
  JsonObject,
  ToolSchema,
} from "./types.js";

type CapabilityFactory = (
  name: string,
  context?: CapabilityContext,
) => Capability;

export function factoryFromPlugin(
  capability: string,
  plugin: Record<string, unknown>,
): CapabilityFactory {
  return (name, context = {}) => {
    const schemas =
      typeof plugin.tool_schemas === "function"
        ? ((plugin.tool_schemas as () => ToolSchema[])() ?? [])
        : [];
    if (typeof plugin.create === "function") {
      const created = (plugin.create as (ctx: CapabilityContext) => unknown)(
        context,
      );
      if (typeof created === "function") {
        const loader = created as Capability["load"] & Pick<Capability, "dispose">;
        return {
          name,
          schemas,
          dispose: loader.dispose?.bind(loader),
          load: (kind, body, params = {}, dependencies = context) =>
            loader(kind, body, params, dependencies),
        };
      }
      const instance = created as { load: Capability["load"] };
      return {
        name,
        schemas,
        load: (kind, body, params = {}, dependencies = context) =>
          instance.load(kind, body, params, dependencies),
      };
    }
    const load = plugin.load as Capability["load"];
    return {
      name: name || capability,
      schemas,
      load: (kind, body, params = {}, dependencies = context) =>
        load(kind, body, params, dependencies),
    };
  };
}

interface ViewResource {
  alias: string;
  kind: string;
  handle: string;
  operations: string[];
}

export function beginSerial(state: { busy: boolean }): void {
  if (state.busy) throw new Error("Reentrant call on a busy serial instance");
  state.busy = true;
}

export class ProcessAdapter {
  private capability: Capability | null = null;
  private capacity = 1;
  private handles: BoundCall["handles"] = {};
  constructor(
    private readonly name: string,
    private readonly client: KernelClient,
    private readonly hello: HelloResult,
    private readonly factory: CapabilityFactory,
  ) {}

  private tools: ToolSchema[] = [];
  private workspace = "";
  private prompt = "";
  private active = new Map<string, AbortController>();

  private async refreshHandles() {
    const view = (await this.client.call("resource.list", {})) as {
      resources: ViewResource[];
    };
    for (const alias of Object.keys(this.handles)) delete this.handles[alias];
    for (const resource of view.resources)
      this.handles[resource.alias] = resource;
  }

  async serve(): Promise<void> {
    await this.refreshHandles();
    const init = (await this.client.call("process.init")) as {
      capacity?: number | null;
      workspace: string;
      prompt?: string;
      policy?: unknown;
      tools?: ToolSchema[];
      changes?: [string, string][];
      card?: JsonObject;
      schemas?: ToolSchema[];
      private?: JsonObject;
    };
    bindPrivateConfig(init.private);
    if (init.capacity === null) this.capacity = Infinity;
    else if (init.capacity !== undefined) {
      if (!Number.isSafeInteger(init.capacity) || init.capacity < 1)
        throw new Error("Invalid process capacity");
      this.capacity = init.capacity;
    }
    this.workspace = init.workspace;
    this.prompt = init.prompt ?? "";
    this.tools = init.tools ?? [];
    this.capability = this.factory(this.name, this.context(""));
    if (init.schemas?.length) this.capability.schemas = init.schemas;
    const policy = init.policy
      ? await this.capability.load("resolve", init.policy)
      : undefined;
    const card = this.name.startsWith("model.")
      ? await declaration_from_card(
          this.name,
          init.card ?? (await load_card(this.name)),
          init.changes,
        )
      : undefined;
    this.client.onRequest(async (message) => {
      if (message.method === "resource.refresh") {
        if (this.handles.workspace)
          for (const active of this.active.values())
            active.abort(new Error("Workspace grant changed"));
        await this.refreshHandles();
        return;
      }
      if (message.method === "kernel.cancel") {
        this.active
          .get(String((message.params as { request_id: string }).request_id))
          ?.abort();
        return;
      }
      const call = message.params as Delivery;
      if (
        !call?.call_id ||
        message.id !== call.call_id ||
        message.method !== call.method
      )
        throw new Error("Invalid capability delivery");
      return this.handle(
        call.method,
        call.params,
        call.call_id,
        call.options,
        call.task_id,
        call.deadline_ms ?? undefined,
        call.file_scope,
      );
    });
    await this.client.call("process.ready", {
      policy,
      card,
      schemas: this.capability.schemas,
    });
    await this.client.listen();
  }

  async handle(
    kind: string,
    body: unknown,
    requestId: string,
    options: Record<string, unknown> = {},
    taskId = this.hello.task_id,
    deadlineMs?: number,
    fileScope?: Delivery["file_scope"],
  ): Promise<unknown> {
    if (this.active.has(requestId)) throw new Error("Duplicate active request");
    if (this.active.size >= this.capacity)
      throw new Error("Process capacity exhausted");
    const remaining = deadlineMs == null ? undefined : deadlineMs - Date.now();
    if (remaining !== undefined && remaining <= 0)
      throw new Error("Request expired");
    const controller = new AbortController();
    const timer =
      remaining === undefined
        ? undefined
        : setTimeout(() => controller.abort(), remaining);
    this.active.set(requestId, controller);
    try {
      return await this.capability?.load(
        kind,
        body,
        options,
        this.context(
          requestId,
          controller.signal,
          taskId,
          deadlineMs,
          fileScope,
        ),
      );
    } finally {
      clearTimeout(timer);
      this.active.delete(requestId);
    }
  }
  async dispose(): Promise<void> {
    for (const controller of this.active.values()) controller.abort();
    try {
      await this.capability?.dispose?.();
    } finally {
      this.client.close();
    }
  }
  private context(
    requestId: string,
    signal?: AbortSignal,
    taskId = this.hello.task_id,
    deadlineMs?: number,
    fileScope?: Delivery["file_scope"],
  ) {
    return bindDependencies(
      this.client,
      {
        pid: this.hello.pid,
        instanceId: this.hello.instance_id,
        generation: this.hello.generation,
        taskId,
        requestId,
        deadlineMs,
        kernelEpoch: this.hello.kernel_epoch,
        handles: this.handles,
        fileScope,
        tools: this.tools,
        workspace: this.workspace,
        prompt: this.prompt,
      },
      signal,
    );
  }
}
