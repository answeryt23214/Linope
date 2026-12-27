import { useEffect, useSyncExternalStore } from "react";
import {
  initialUiState,
  cancellationTargets,
  restoreSnapshot,
  reduceViewEvent,
  openConversation,
} from "./state";
import type { ViewEvent } from "./state";
import type { KernelSnapshot } from "../../../../tui/requests";
type Change = { topic: string; value: string };
type ProcessInput = {
  capability: string;
  changes?: Change[];
  count?: number;
  cwd?: string;
  maxRuntimeSeconds?: number;
  shares?: string[];
  with?: Array<{ kind: string; identity: string }>;
  once?: boolean;
  ping?: boolean;
  envFile?: string;
  envKeys?: string[];
};
type CapabilityInput = {
  capability: string;
  kind: "tool" | "sandbox";
  body: Record<string, unknown>;
  hold?: boolean;
  cwd?: string;
};
let state = initialUiState();
const listeners = new Set<() => void>();
const tails = new Map<string, Promise<unknown>>();
let lastSeq = -1;
let snapshotGeneration = 0;
const notify = () => {
  for (const listener of listeners) listener();
};
const apply = (event: ViewEvent) => {
  state = reduceViewEvent(state, event);
  notify();
};
const id = () => "req_" + crypto.randomUUID();
const kernel = () => window.linopeDesktop?.kernel;
let users = 0;
let selectedModel = "";
let close: undefined | (() => void);
const changeArgs = (changes: Change[] = []) =>
  changes.flatMap((c) => ["--change", c.topic + "=" + c.value]);
async function execute(argv: string[], requestId = id(), instanceId?: string) {
  const epoch = state.epoch;
  const generation = snapshotGeneration;
  if (!kernel()) throw new Error("桌面桥接不可用");
  apply({ kind: "action.accepted", request_id: requestId, data: {} });
  try {
    const value = await kernel()!.call("command.execute", {
      argv,
      expected_epoch: epoch,
      expected_instance_id: instanceId,
      request_id: requestId,
    });
    if (epoch !== state.epoch) throw new Error("内核已重启");
    apply({
      kind: "action.completed",
      request_id: requestId,
      data: {
        result: value,
        action: argv.join(" ") === "model list" ? "model.catalog" : "",
      },
    });
    return value as any;
  } catch (error) {
    if (epoch !== state.epoch) throw error;
    // A lost RPC does not cancel a running request on the kernel.
    if (instanceId && (state.connection !== "ready" || generation !== snapshotGeneration))
      throw error;
    apply({
      kind: "action.failed",
      request_id: requestId,
      data: { error: String(error) },
    });
    throw error;
  }
}
function queue<T>(key: string, work: () => Promise<T>) {
  const epoch = state.epoch;
  const result = (tails.get(key) ?? Promise.resolve())
    .catch(() => {})
    .then(() => epoch === state.epoch ? work() : undefined);
  tails.set(key, result);
  void result
    .catch(() => {})
    .finally(() => {
      if (tails.get(key) === result) tails.delete(key);
    });
  return result;
}
function submit(argv: string[]) {
  const key = id();
  void queue("actions", () => execute(argv, key));
  return key;
}
function sendToProcess({ pid, text }: { pid: number; text: string }) {
  const key = id();
  const c = state.conversations.find((c) => c.pid === String(pid));
  const process = state.processes.find((p) => p.id === String(pid));
  if (!process?.instanceId || (c && c.instanceId !== process.instanceId)) return "";
  apply({
    kind: "turn.started",
    pid,
    instance_id: process.instanceId,
    request_id: key,
    data: { text },
  });
  void execute(["load", "tool", String(pid), "with", "model", "--", text], key, process.instanceId)
    .catch(() => {});
  return key;
}
const actions = {
  configureMemory: ({
    backend,
    path,
  }: {
    backend: "memory" | "local";
    path?: string;
  }) =>
    submit(["memory", "backend", backend, ...(path ? ["--path", path] : [])]),
  configureModel: ({
    cores,
    capability,
    changes,
  }: {
    cores?: number;
    capability?: string;
    changes?: Change[];
  }) => {
    const key = id();
    void queue("actions", async () => {
      if (cores) await execute(["model", "cores", String(cores)]);
      if (capability)
        await execute(
          ["model", "use", capability, ...changeArgs(changes)],
          key,
        );
    });
    return key;
  },
  createProcess: (input: ProcessInput) =>
    submit([
      "process",
      "start",
      input.capability,
      ...changeArgs(input.changes),
      ...(input.count ? ["--count", String(input.count)] : []),
    ]),
  loadModelCatalog: () => submit(["model", "list"]),
  loadEnvironment: ({ path }: { path: string; keys?: string[] }) =>
    submit(["load", "env", path]),
  saveSecret: ({ key, value }: { key: string; value: string }) => {
    const requestId = id();
    void queue("actions", async () => {
      apply({ kind: "action.accepted", request_id: requestId, data: {} });
      try {
        await kernel()!.call("secrets.set", { name: key, value });
        apply({
          kind: "action.completed",
          request_id: requestId,
          data: { result: { saved: true } },
        });
      } catch {
        apply({
          kind: "action.failed",
          request_id: requestId,
          data: { error: "凭据保存失败" },
        });
      }
    });
    return requestId;
  },
  sendToProcess,
};
function snapshot(value: unknown) {
  const data = value as KernelSnapshot;
  if (state.epoch !== data.epoch) {
    tails.clear();
    lastSeq = -1;
  }
  if (data.seq !== undefined && data.seq < lastSeq) return;
  lastSeq = data.seq ?? lastSeq;
  snapshotGeneration++;
  selectedModel = data.model?.capability ?? "";
  state = restoreSnapshot(state, data);
  notify();
}
function event(event: ViewEvent) {
  if (event.kind === "kernel.snapshot") {
    snapshot(event.data);
    return;
  }
  if (event.kind === "connection") {
    state = {
      ...state,
      connection: event.data.state === "ready" ? "ready" : "unavailable",
      clerk: event.data.state === "ready" ? "here" : "away",
    };
    notify();
    return;
  }
  if (event.seq !== undefined) {
    if (event.seq <= lastSeq) return;
    lastSeq = event.seq;
  }
  if (event.kind === "process.started" && event.data.service) return;
  if (event.data?.capability === "context_scheduler")
    event = {
      ...event,
      data: { ...event.data, capability: "context_scheduler.linope_scheduler" },
    };
  if (event.kind === "model.configured") selectedModel = String(event.data.capability);
  if (
    event.kind === "process.started" &&
    !state.conversations.some(
      (c) =>
        c.pid === String(event.pid) ||
        (!c.pid && c.createRequestId === event.request_id),
    )
  ) {
    state = openConversation(state, {
      id: "process-" + event.instance_id,
      instanceId: event.instance_id,
      pid: String(event.pid),
      capability: String(event.data.capability),
      createRequestId: "",
      queue: [],
      awaiting: false,
    });
  }
  apply(event);
}
function acquire() {
  if (users++ === 0) {
    close = kernel()?.subscribe(event);
    void kernel()
      ?.connect()
      .then(snapshot)
      .catch((error) =>
        apply({ kind: "diagnostic", data: { message: String(error) } }),
      );
  }
  return () => {
    if (--users === 0) {
      close?.();
      close = undefined;
    }
  };
}
export function useDesktopState() {
  const value = useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => state,
  );
  useEffect(acquire, []);
  return {
    state: value,
    actions,
    canSend: value.connection === "ready",
    connection: value.connection,
    conversations: value.conversations,
    modelCatalog: value.modelCatalog,
    turns: value.turns,
    callCapability: async (input: CapabilityInput) => {
      const result = await queue("actions", () => execute(["process", "start", input.capability]));
      if (!result) throw new Error("内核已重启");
      const { pid, instance_id } = result.processes[0];
      try {
        return await execute([
          "load",
          input.kind,
          String(pid),
          "--",
          JSON.stringify(input.body),
        ], id(), instance_id);
      } finally {
        if (!input.hold) await queue("actions", () => execute(["process", "stop", String(pid)], id(), instance_id));
      }
    },
    newConversation: (
      capability: string,
      changes?: Change[],
      text?: string,
    ) => {
      const conversationId = id(),
        requestId = id();
      state = openConversation(state, {
        id: conversationId,
        pid: "",
        capability,
        createRequestId: requestId,
        queue: [],
        awaiting: false,
      });
      notify();
      void queue("actions", async () => {
        const selected = changes?.find((c) => c.topic === "model")?.value;
        if (selected && selected !== selectedModel)
          await execute(["model", "use", selected]);
        const result = await execute(
          [
            "process",
            "start",
            capability,
            ...changeArgs(changes?.filter((c) => c.topic !== "model")),
          ],
          requestId,
        );
        const pid = String(result.processes[0].pid);
        apply({
          kind: "process.started",
          pid: Number(pid),
          instance_id: result.processes[0].instance_id,
          request_id: requestId,
          data: { capability },
        });
        if (text) sendToProcess({ pid: Number(pid), text });
      });
      return conversationId;
    },
    sendToConversation: (conversation: string, text: string) => {
      const c = state.conversations.find((c) => c.id === conversation);
      return c?.pid && c.instanceId && state.processes.some(p => p.instanceId === c.instanceId)
        ? sendToProcess({ pid: Number(c.pid), text }) : "";
    },
    send: (_text: string) => {
      apply({
        kind: "diagnostic",
        data: { message: "请先选择一个进程或新建对话" },
      });
      return "";
    },
    stop: (pid?: string, request?: string) => {
      for (const request_id of cancellationTargets(state, pid, request))
        void kernel()?.call("kernel.cancel", { request_id }).catch(error =>
          apply({ kind: "diagnostic", request_id, data: { message: String(error) } }),
        );
    },
  };
}
