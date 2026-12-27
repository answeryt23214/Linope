// Local view-model projection, independent of a transport.
import {
  historyTurns,
  progressText,
  requestPosition,
  snapshotRequests,
  type KernelSnapshot,
  type RunningRequest,
} from "../../../../tui/requests";

export type ViewEvent = {
  kind: string;
  data: Record<string, unknown>;
  request_id?: string;
  turn_id?: string;
  pid?: number;
  version?: number;
  seq?: number;
  instance_id?: string;
  task_id?: string;
};

export type ContextRequestView = {
  requestId: string;
  taskIds: string[];
  status: string;
  archive: string;
  caller?: {
    pid?: number;
    instanceId?: string;
    taskId?: string;
    requestId?: string;
  };
};

export type ContextInstanceView = {
  pid: number;
  instanceId: string;
  kernelEpoch: string;
  requests: ContextRequestView[];
};

export type UiTurn = {
  id: string;
  role: "assistant" | "error" | "system" | "user";
  reasoning?: string;
  rawText?: string;
  requestId?: string;
  stream?: boolean;
  text: string;
  turnId?: string;
};

export type UiProcess = {
  instanceId?: string;
  id: string;
  capability: string;
  activity: "waiting" | "busy" | "away";
};

export type UiTask = {
  changed: string[];
  id: string;
  leader: boolean;
  pc: string;
  pid: string;
  registers: Record<string, unknown>;
};

export type ModelPlugin = {
  capability: string;
  card_id: string;
  plugin: string;
  provider: string;
  interface: string;
  model: string;
  base_url: string;
  api_key_env: string;
  changes: string[];
  parameters: Record<string, unknown>;
  context_limit: number;
  ready: boolean;
  error: string | null;
};

export type ActionLifecycle =
  | { status: "accepted" }
  | { status: "completed"; result?: unknown }
  | { status: "failed"; error: string };

export type UiConversation = {
  instanceId?: string;
  id: string;
  capability: string;
  pid: string;
  createRequestId: string;
  queue: string[];
  awaiting: boolean;
};

export type UiState = {
  epoch?: string;
  snapshotSeq?: number;
  running: Map<string, RunningRequest>;
  completedRequests: Set<string>;
  connection: "ready" | "closed" | "unavailable";
  cwd: string;
  clerk: "here" | "away";
  failedRequests: Set<string>;
  capabilityCalls: Set<string>;
  actionStates: Map<string, ActionLifecycle>;
  modelCatalog: ModelPlugin[];
  processes: UiProcess[];
  tasks: UiTask[];
  conversations: UiConversation[];
  requestConversation: Map<string, string>;
  hosted: Record<string, UiTurn[]>;
  chatRequest: string;
  status: "ready" | "running";
  turns: UiTurn[];
  activeTurns: Map<string, string>;
  turnRequests: Map<string, string>;
  contextDirectory: ContextInstanceView[];
};

let nextTurnId = 0;

function createTurnId(prefix: string): string {
  nextTurnId += 1;
  return `${prefix}-${nextTurnId}`;
}

export function forKernelEpoch(state: UiState, epoch: string): UiState {
  if (state.epoch === epoch) return state;
  return { ...initialUiState(), epoch };
}

export function initialUiState(cwd = ""): UiState {
  return {
    activeTurns: new Map(),
    running: new Map(),
    completedRequests: new Set(),
    clerk: "away",
    connection: "unavailable",
    cwd,
    failedRequests: new Set(),
    capabilityCalls: new Set(),
    actionStates: new Map(),
    modelCatalog: [],
    processes: [],
    tasks: [],
    conversations: [],
    requestConversation: new Map(),
    hosted: {},
    chatRequest: "",
    status: "ready",
    turns: [],
    turnRequests: new Map(),
    contextDirectory: [],
  };
}

export function filterContextDirectory(
  rows: ContextInstanceView[],
  query: {
    pid?: number;
    instanceId?: string;
    taskId?: string;
    requestId?: string;
    includeHistory?: boolean;
  },
): ContextInstanceView[] {
  const matched = rows.filter((row) => {
    if (query.pid !== undefined && row.pid !== query.pid) return false;
    if (query.instanceId && row.instanceId !== query.instanceId) return false;
    return true;
  });
  const visible =
    query.includeHistory || query.instanceId
      ? matched
      : matched.filter(
          (row, index, all) =>
            all.findIndex((item) => item.pid === row.pid) === index,
        );
  return visible.map((row) => ({
    ...row,
    requests: row.requests.filter((request) => {
      if (query.taskId && !request.taskIds.includes(query.taskId)) return false;
      if (query.requestId && request.requestId !== query.requestId)
        return false;
      return true;
    }),
  }));
}

export function appendUserTurn(
  state: UiState,
  text: string,
  id = createTurnId("user"),
  requestId = "",
): UiState {
  return {
    ...state,
    chatRequest: requestId || state.chatRequest,
    status: "running",
    turns: [...state.turns, { id, role: "user", text, requestId }],
  };
}

export function appendLoopUser(
  state: UiState,
  input: {
    capability: string;
    conversationId?: string;
    pid?: string;
    requestId?: string;
    text: string;
  },
  id = createTurnId("user"),
): UiState {
  const key = input.pid
    ? input.pid
    : input.conversationId
      ? `conversation:${input.conversationId}`
      : `capability:${input.capability}`;
  return {
    ...state,
    hosted: {
      ...state.hosted,
      [key]: [
        ...(state.hosted[key] ?? []),
        { id, role: "user", text: input.text, ...(input.requestId ? {requestId:input.requestId} : {}) },
      ],
    },
  };
}

export function openConversation(
  state: UiState,
  conversation: UiConversation,
  text = "",
): UiState {
  let next: UiState = {
    ...state,
    conversations: [...state.conversations, conversation],
    requestConversation: new Map(state.requestConversation),
  };
  if (conversation.createRequestId) {
    next.requestConversation.set(conversation.createRequestId, conversation.id);
  }
  if (!text) return next;
  next = appendLoopUser(next, {
    capability: conversation.capability,
    conversationId: conversation.id,
    text,
  });
  return enqueueConversation(next, conversation.id, text);
}

export function enqueueConversation(
  state: UiState,
  conversationId: string,
  text: string,
): UiState {
  return {
    ...state,
    conversations: state.conversations.map((conversation) =>
      conversation.id === conversationId
        ? {
            ...conversation,
            awaiting: true,
            queue: [...conversation.queue, text],
          }
        : conversation,
    ),
  };
}

export function dequeueConversation(
  state: UiState,
  conversationId: string,
): UiState {
  return {
    ...state,
    conversations: state.conversations.map((conversation) =>
      conversation.id === conversationId
        ? {
            ...conversation,
            awaiting: true,
            queue: conversation.queue.slice(1),
          }
        : conversation,
    ),
  };
}

export function bindRequest(
  state: UiState,
  requestId: string,
  conversationId: string,
): UiState {
  const requestConversation = new Map(state.requestConversation);
  requestConversation.set(requestId, conversationId);
  const conversation = state.conversations.find(
    (item) => item.id === conversationId,
  );
  if (!conversation) return { ...state, requestConversation };
  const keys = [
    conversation.pid,
    `conversation:${conversation.id}`,
    `capability:${conversation.capability}`,
  ].filter((key) => key);
  for (const key of keys) {
    const list = state.hosted[key];
    if (!list) continue;
    const index = list.findIndex(
      (item) => item.role === "user" && !item.requestId,
    );
    if (index < 0) continue;
    return {
      ...state,
      hosted: {
        ...state.hosted,
        [key]: list.map((item, itemIndex) =>
          itemIndex === index ? { ...item, requestId } : item,
        ),
      },
      requestConversation,
    };
  }
  return { ...state, requestConversation };
}

export function currentWindowLines(
  state: UiState,
  conversation: { id: string; pid: string } | null,
): string[] {
  const seen = new Set<string>();
  const lines: string[] = [];
  const take = (items: UiTurn[] | undefined) => {
    for (const item of items ?? []) {
      if (seen.has(item.id)) continue;
      seen.add(item.id);
      if (item.role !== "user" && item.role !== "assistant") continue;
      lines.push(item.text);
    }
  };
  if (!conversation) {
    take(state.turns);
    return lines;
  }
  take(state.hosted[`conversation:${conversation.id}`]);
  if (conversation.pid) take(state.hosted[conversation.pid]);
  return lines;
}

export function estimateTokens(text: string): number {
  if (!text) return 0;
  return Math.max(1, Math.floor((text.length + 3) / 4));
}

export function occupiedTokens(systemPrompt: string, lines: string[]): number {
  return lines.reduce(
    (sum, line) => sum + estimateTokens(line),
    estimateTokens(systemPrompt),
  );
}

export function hostedMessages(
  state: UiState,
  capability?: string,
  pid?: string,
): UiTurn[] {
  const seen = new Set<string>();
  const merged: UiTurn[] = [];
  const add = (items: UiTurn[] | undefined) => {
    for (const item of items ?? []) {
      if (seen.has(item.id)) continue;
      seen.add(item.id);
      merged.push(item);
    }
  };
  if (capability) add(state.hosted[`capability:${capability}`]);
  if (pid) add(state.hosted[pid]);
  for (const conversation of state.conversations) {
    if (capability && conversation.capability !== capability) continue;
    if (pid && conversation.pid && conversation.pid !== pid) continue;
    add(state.hosted[`conversation:${conversation.id}`]);
    if (conversation.pid) add(state.hosted[conversation.pid]);
  }
  return merged;
}

export function markUnavailable(state: UiState, text: string): UiState {
  return {
    ...state,
    connection: "unavailable",
    turns: appendMessage(state, "error", text),
  };
}

export function appendErrorMessage(
  state: UiState,
  text: string,
  conversationId = "",
): UiState {
  const conversation = conversationId
    ? state.conversations.find((item) => item.id === conversationId)
    : undefined;
  const key = conversation
    ? conversation.pid || `conversation:${conversation.id}`
    : "";
  if (!key) {
    return {
      ...state,
      turns: appendMessage(state, "error", text),
    };
  }
  return {
    ...state,
    hosted: {
      ...state.hosted,
      [key]: [
        ...(state.hosted[key] ?? []),
        { id: createTurnId("error"), role: "error", text },
      ],
    },
  };
}

export function cancellationTargets(state: UiState, pid?: string, request?: string) {
  return [...state.activeTurns]
    .filter(([id, target]) => (!pid || pid === target) && (!request || id === request))
    .map(([id]) => id);
}

export function restoreSnapshot(previous: UiState, data: KernelSnapshot): UiState {
  const state = forKernelEpoch(previous, data.epoch);
  if (data.seq !== undefined && state.snapshotSeq !== undefined && data.seq < state.snapshotSeq)
    return state;
  const { processes, running } = snapshotRequests(data);
  const activeTurns = new Map<string, string>();
  const next: UiState = {
    ...state,
    snapshotSeq: data.seq,
    cwd: data.workspace,
    clerk: "here",
    connection: "ready",
    running,
    activeTurns,
    turnRequests: new Map([...state.turnRequests].filter(([, id]) => running.has(id))),
    requestConversation: new Map(),
    completedRequests: new Set(),
    failedRequests: new Set(),
    hosted: { ...state.hosted },
    processes: processes.map(p => ({
      id: String(p.pid),
      instanceId: p.instance_id,
      capability: p.capability === "context_scheduler" ? "context_scheduler.linope_scheduler" : p.capability,
      activity: "waiting",
    })),
    conversations: state.conversations.filter(c => !c.pid || processes.some(p =>
      String(p.pid) === c.pid && (!c.instanceId || c.instanceId === p.instance_id)
    )).map(c => ({ ...c, awaiting: !c.pid ? c.awaiting : c.queue.length > 0 })),
    turns: state.turns.filter(t => {
      const id = t.requestId ?? "";
      return running.has(id) ? running.get(id)?.pid == null : !t.stream && !state.activeTurns.has(id);
    }),
  };
  for (const c of next.conversations) {
    if (!c.pid && c.createRequestId) next.requestConversation.set(c.createRequestId, c.id);
  }
  for (const p of next.processes) {
    const c = next.conversations.find(c => c.pid === p.id);
    if (c) c.instanceId = p.instanceId;
    else next.conversations.push({
      id: "process-" + p.instanceId,
      instanceId: p.instanceId,
      pid: p.id,
      capability: p.capability,
      createRequestId: "",
      queue: [],
      awaiting: false,
    });
  }
  // A history page contains only committed turns. Keep live bubbles by ID,
  // never by matching prompt text (two identical questions can run together).
  for (const pid of new Set([...Object.keys(next.hosted), ...Object.keys(data.history ?? {})])) {
    if (!/^\d+$/.test(pid)) continue;
    const old = state.processes.find(p => p.id === pid);
    const current = next.processes.find(p => p.id === pid);
    const items = old?.instanceId && old.instanceId !== current?.instanceId ? [] : state.hosted[pid] ?? [];
    const page = data.history?.[pid];
    const kept = items.filter(item => {
      const id = item.requestId ?? "";
      if (running.has(id)) return String(running.get(id)?.pid ?? "") === pid;
      return !page && !item.stream && !state.activeTurns.has(id);
    });
    const history = page ? historyTurns(page).map((row, index) => ({
      ...row, id: `history-${pid}-${index}`,
    })) : [];
    next.hosted[pid] = [...history, ...kept];
  }
  for (const row of running.values()) {
    startRequest(next, row);
  }
  next.chatRequest = running.has(state.chatRequest) ? state.chatRequest : "";
  next.status = [...activeTurns.values()].includes("") ? "running" : "ready";
  return next;
}

function startRequest(state: UiState, row: RunningRequest) {
  const id = row.request_id;
  const pid = String(row.pid ?? "");
  if (pid && state.activeTurns.get(id) === "") {
    const moved = state.turns.filter(t => t.requestId === id);
    state.turns = state.turns.filter(t => t.requestId !== id);
    hostedList(state, pid).push(...moved);
  }
  state.activeTurns.set(id, pid);
  const c = pid && state.conversations.find(c => c.pid === pid);
  if (c) {
    c.awaiting = true;
    state.requestConversation.set(id, c.id);
  }
  const list = pid ? hostedList(state, pid) : state.turns;
  if (row.text && !list.some(item => item.role === "user" && item.requestId === id)) {
    const index = list.findIndex(item => item.requestId === id);
    list.splice(index < 0 ? list.length : index, 0, {
      id: createTurnId("user"), requestId: id, role: "user", text: row.text,
    });
  }
}

export function reduceViewEvent(state: UiState, event: ViewEvent): UiState {
  if (event.kind === "kernel.snapshot")
    return restoreSnapshot(state, event.data as KernelSnapshot);
  if (event.seq !== undefined && state.snapshotSeq !== undefined && event.seq <= state.snapshotSeq)
    return state;
  const requestId = event.request_id || (event.turn_id && state.turnRequests.get(event.turn_id)) || "";
  const id = requestId || event.turn_id || "";
  const target = state.activeTurns.get(id);
  event = {
    ...event,
    pid: target ? Number(target) : event.pid ?? undefined,
    request_id: requestId || undefined,
    turn_id: event.turn_id || requestId || undefined,
  };
  if (id && state.completedRequests.has(id) && [
    "turn.started", "turn.completed", "command.completed", "command.failed",
    "model.delta", "model.reasoning.delta", "process.progress", "capability.notice",
  ].includes(event.kind)) return state;
  const next: UiState = {
    ...state,
    activeTurns: new Map(state.activeTurns),
    running: new Map(state.running),
    completedRequests: new Set(state.completedRequests),
    failedRequests: new Set(state.failedRequests),
    capabilityCalls: new Set(state.capabilityCalls),
    actionStates: new Map(state.actionStates),
    conversations: state.conversations.map((conversation) => ({
      ...conversation,
      queue: [...conversation.queue],
    })),
    requestConversation: new Map(state.requestConversation),
    processes: state.processes.map((process) => ({ ...process })),
    tasks: state.tasks.map((task) => ({
      ...task,
      changed: [...task.changed],
      registers: { ...task.registers },
    })),
    hosted: Object.fromEntries(
      Object.entries(state.hosted).map(([key, items]) => [
        key,
        items.map((item) => ({ ...item })),
      ]),
    ),
    turns: [...state.turns],
    turnRequests: new Map(state.turnRequests),
  };

  if (id && ["turn.completed", "command.completed", "command.failed", "action.failed"].includes(event.kind)) {
    next.activeTurns.delete(id);
    next.running.delete(id);
    next.completedRequests.add(id);
    for (const [turn, request] of next.turnRequests) {
      if (request === id) next.turnRequests.delete(turn);
    }
    finishConversation(next, event.pid);
    if (!target && ![...next.activeTurns.values()].includes("")) next.status = "ready";
  }

  switch (event.kind) {
    case "session.started":
      next.clerk = "here";
      next.connection = "ready";
      next.cwd = textOf(event.data.cwd) || next.cwd;
      return next;
    case "context.directory":
      next.contextDirectory = directoryOf(event.data);
      return next;
    case "context.archived": {
      const requestId = event.request_id || textOf(event.data.request_id);
      const archive = textOf(event.data.archive);
      if (!requestId || !archive) return next;
      next.contextDirectory = next.contextDirectory.map((row) => ({
        ...row,
        requests: row.requests.map((request) =>
          request.requestId === requestId ? { ...request, archive } : request,
        ),
      }));
      return next;
    }
    case "session.closed":
      next.clerk = "away";
      next.connection = "closed";
      next.processes = [];
      next.tasks = [];
      next.hosted = {};
      next.conversations = [];
      next.requestConversation = new Map();
      next.activeTurns = new Map();
      next.running.clear();
      next.completedRequests.clear();
      next.turnRequests = new Map();
      next.capabilityCalls = new Set();
      next.chatRequest = "";
      next.status = "ready";
      return next;
    case "process.started": {
      if (event.pid === undefined) return next;
      const capability = textOf(event.data.capability);
      const pid = String(event.pid);
      upsertProcess(next, pid, capability, "waiting", event.instance_id);
      const pendingKey = capability ? `capability:${capability}` : "";
      const pending = pendingKey ? next.hosted[pendingKey] : undefined;
      if (pending) {
        next.hosted[pid] = [...(next.hosted[pid] ?? []), ...pending];
        delete next.hosted[pendingKey];
      }
      const conversation =
        next.conversations.find(
          (item) =>
            item.createRequestId &&
            item.createRequestId === event.request_id &&
            !item.pid,
        );
      if (conversation) {
        conversation.pid = pid;
        conversation.instanceId = event.instance_id;
        const waitingKey = `conversation:${conversation.id}`;
        const waiting = next.hosted[waitingKey];
        if (waiting) {
          next.hosted[pid] = [...(next.hosted[pid] ?? []), ...waiting];
          delete next.hosted[waitingKey];
        }
      }
      return next;
    }
    case "process.activity":
      if (event.pid === undefined) return next;
      upsertProcess(
        next,
        String(event.pid),
        textOf(event.data.capability),
        activityOf(event.data.activity),
      );
      if (activityOf(event.data.activity) === "away") {
        const id = String(event.pid);
        next.processes = next.processes.filter((process) => process.id !== id);
        next.tasks = next.tasks.filter((task) => task.pid !== id);
      }
      return next;
    case "process.closed":
      if (event.pid !== undefined) {
        const id = String(event.pid);
        next.processes = next.processes.filter((process) => process.id !== id);
        next.tasks = next.tasks.filter((task) => task.pid !== id);
      }
      return next;
    case "task.step": {
      const task = taskOf(event, state.tasks);
      if (!task) return next;
      const index = next.tasks.findIndex(
        (item) => item.id === task.id && item.pid === task.pid,
      );
      if (index >= 0) next.tasks[index] = task;
      else next.tasks.push(task);
      return next;
    }
    case "turn.started":
      if (id) {
        const row = {
          ...next.running.get(id),
          request_id: id,
          pid: event.pid,
          instance_id: event.instance_id,
          text: textOf(event.data.text) || next.running.get(id)?.text,
        };
        next.running.set(id, row);
        startRequest(next, row);
        if (event.turn_id && requestId && event.turn_id !== requestId)
          next.turnRequests.set(event.turn_id, requestId);
      }
      next.status = !id || [...next.activeTurns.values()].includes("") ? "running" : "ready";
      return next;
    case "model.delta":
      appendStreamTo(
        routeText(next, event),
        textOf(event.data.text),
        event.turn_id ?? "",
        requestId,
      );
      return next;
    case "model.reasoning.delta":
      appendReasoningTo(
        routeText(next, event),
        textOf(event.data.text),
        event.turn_id ?? "",
        requestId,
      );
      return next;
    case "turn.completed":
    case "command.completed":
      if (event.request_id && next.capabilityCalls.has(event.request_id)) return next;
      if (event.kind === "turn.completed" || event.pid !== undefined || state.activeTurns.has(id) ||
          (requestId && next.turns.some(t => t.stream && t.requestId === requestId)) ||
          textOf(event.data.command).startsWith("model run -- ")) {
        const result = event.data.result;
        const target = next.processes.find(p => p.id === String(event.pid));
        const list = routeText(next, event);
        if (Array.isArray(result) && (target?.capability === "context_scheduler" ||
            target?.capability === "context_scheduler.linope_scheduler")) {
          appendNotice(list, event, "system", "上下文查询结果\n" + JSON.stringify(result, null, 2));
        } else {
          completeList(list, event, result, requestId);
        }
      } else {
        showCommandValue(next, event, routeText(next, event));
      }
      finishChat(next, event.request_id);
      return next;
    case "action.accepted":
      if (event.request_id) {
        next.actionStates.set(event.request_id, { status: "accepted" });
        if (event.data.action === "capability.call")
          next.capabilityCalls.add(event.request_id);
      }
      return next;
    case "command.failed":
      if (failureSeen(next, event)) return next;
      appendFailure(routeText(next, event), event, errorText(event.data.error) || errorText(event.data));
      finishChat(next, event.request_id);
      return next;
    case "action.completed":
      if (event.request_id) {
        next.actionStates.set(event.request_id, {
          result: event.data.result,
          status: "completed",
        });
      }
      if (event.data.action === "model.catalog") {
        next.modelCatalog = modelCatalogOf(event.data.result);
      }
      return next;
    case "action.failed":
      if (event.request_id) {
        next.actionStates.set(event.request_id, {
          error: errorText(event.data.error) || "连接动作失败",
          status: "failed",
        });
      }
      if (
        event.data.action === "capability.call" ||
        (event.request_id !== undefined &&
          next.capabilityCalls.has(event.request_id))
      ) {
        return next;
      }
      if (failureSeen(next, event)) return next;
      appendFailure(routeText(next, event), event, errorText(event.data.error) || "连接动作失败");
      finishChat(next, event.request_id);
      releaseConversation(next, event.request_id);
      return next;
    case "protocol.error":
    case "diagnostic":
      appendNotice(
        routeText(next, event),
        event,
        "error",
        textOf(event.data.message) || "Invalid kernel event",
      );
      return next;
    case "agent.error":
      appendNotice(routeText(next, event), event, "error", textOf(event.data.text));
      return next;
    case "memory.expired": {
      const files = Array.isArray(event.data.files) ? event.data.files : [];
      const lines = files.flatMap((item) => {
        if (!item || typeof item !== "object") return [];
        const row = item as { name?: unknown; until?: unknown };
        const name = textOf(row.name);
        if (!name) return [];
        return [`${name} 已到期，到期时间 ${textOf(row.until)}`];
      });
      if (lines.length > 0)
        appendSystemTo(routeText(next, event), lines.join("\n"));
      return next;
    }
    case "process.progress":
    case "capability.notice":
      appendNotice(routeText(next, event), event, event.data.kind === "agent.error" ? "error" : "system", progressText(event.data));
      return next;
    default:
      return next;
  }
}

function completeList(
  list: UiTurn[],
  event: ViewEvent,
  completedResult: unknown | undefined,
  requestId: string,
): void {
  const turnId = event.turn_id ?? "";
  const error = event.data.error;
  if (error) {
    appendFailure(list, event, errorText(error));
    return;
  }

  const content = modelContent(
    completedResult === undefined ? event.data.result : completedResult,
  );
  const index = streamingIndex(list, turnId, requestId);
  if (index >= 0) {
    const current = list[index];
    list[index] = {
      ...current,
      reasoning: content.reasoning || current.reasoning,
      stream: false,
      text: content.text || current.text,
      ...(turnId ? { turnId } : {}),
    };
    return;
  }
  if (!content.text && !content.reasoning) return;
  const bubble: UiTurn = {
    id: createTurnId("assistant"),
    requestId,
    reasoning: content.reasoning || undefined,
    role: "assistant",
    text: content.text,
    ...(turnId ? { turnId } : {}),
  };
  if (!turnId) {
    list.push(bubble);
    return;
  }
  list.splice(requestPosition(list, requestId), 0, bubble);
}

function appendStreamTo(
  list: UiTurn[],
  text: string,
  turnId: string,
  requestId: string,
): void {
  if (!text) return;
  const index = streamingIndex(list, turnId, requestId);
  if (index >= 0) {
    const current = list[index];
    const rawText = `${current.rawText ?? current.text}${text}`;
    list[index] = {
      ...current,
      rawText,
      text: stripHiddenReasoning(rawText),
      ...(turnId ? { turnId } : {}),
    };
    return;
  }
  if (!turnId) {
    const last = list.at(-1);
    const rawText = `${last?.role === "assistant" ? (last.rawText ?? last.text) : ""}${text}`;
    list.push({
      id: createTurnId("assistant"),
      rawText,
      role: "assistant",
      stream: true,
      text: stripHiddenReasoning(rawText),
    });
    return;
  }
  const rawText = text;
  list.splice(requestPosition(list, requestId), 0, {
    id: createTurnId("assistant"),
    requestId,
    rawText,
    role: "assistant",
    stream: true,
    text: stripHiddenReasoning(rawText),
    turnId,
  });
}

function appendReasoningTo(
  list: UiTurn[],
  text: string,
  turnId: string,
  requestId: string,
): void {
  if (!text) return;
  const index = streamingIndex(list, turnId, requestId);
  if (index >= 0) {
    const current = list[index];
    list[index] = {
      ...current,
      reasoning: `${current.reasoning ?? ""}${text}`,
      ...(turnId ? { turnId } : {}),
    };
    return;
  }
  const bubble: UiTurn = {
    id: createTurnId("assistant"),
    requestId,
    reasoning: text,
    role: "assistant",
    stream: true,
    text: "",
    ...(turnId ? { turnId } : {}),
  };
  if (!turnId) {
    list.push(bubble);
    return;
  }
  list.splice(requestPosition(list, requestId), 0, bubble);
}

function streamingIndex(list: UiTurn[], turnId: string, requestId: string): number {
  if (turnId) {
    for (let index = list.length - 1; index >= 0; index -= 1) {
      const item = list[index];
      if (item?.role === "assistant" && item.stream &&
          (requestId ? item.requestId === requestId : item.turnId === turnId))
        return index;
    }
    return -1;
  }
  const last = list.at(-1);
  return last?.role === "assistant" && last.stream && !last.requestId ? list.length - 1 : -1;
}

function appendFailure(list: UiTurn[], event: ViewEvent, text: string) {
  const index = streamingIndex(list, event.turn_id ?? "", event.request_id ?? "");
  if (index >= 0) list[index] = { ...list[index], stream: false };
  appendNotice(list, event, "error", text);
}

function appendNotice(list: UiTurn[], event: ViewEvent, role: "error" | "system", text: string) {
  if (!text) return;
  const requestId = event.request_id;
  list.splice(requestPosition(list, requestId), 0, {
    id: createTurnId(role), role, text, requestId, turnId: event.turn_id,
  });
}

function appendSystemTo(list: UiTurn[], text: string): void {
  if (text) {
    list.push({ id: createTurnId("system"), role: "system", text });
  }
}

function finishChat(state: UiState, requestId: string | undefined): void {
  if (!requestId || requestId !== state.chatRequest) return;
  state.chatRequest = "";
  state.status = "ready";
}

function finishConversation(state: UiState, pid: number | undefined): void {
  if (pid === undefined) return;
  const id = String(pid);
  for (const activePid of state.activeTurns.values()) {
    if (activePid === id) return;
  }
  for (const conversation of state.conversations) {
    if (conversation.pid === id && conversation.queue.length === 0) {
      conversation.awaiting = false;
    }
  }
}

function releaseConversation(
  state: UiState,
  requestId: string | undefined,
): void {
  if (!requestId) return;
  const conversationId = state.requestConversation.get(requestId);
  if (!conversationId) return;
  const conversation = state.conversations.find(
    (item) => item.id === conversationId,
  );
  if (!conversation) return;
  conversation.awaiting = !!conversation.pid && [...state.activeTurns.values()].includes(conversation.pid);
  if (!conversation.pid && requestId === conversation.createRequestId) {
    conversation.queue = [];
  }
}

function routeText(state: UiState, event: ViewEvent): UiTurn[] {
  if (event.pid !== undefined) return hostedList(state, String(event.pid));
  const conversationId = event.request_id
    ? state.requestConversation.get(event.request_id)
    : "";
  if (conversationId) {
    const conversation = state.conversations.find(
      (item) => item.id === conversationId,
    );
    return hostedList(
      state,
      conversation?.pid || `conversation:${conversationId}`,
    );
  }
  return state.turns;
}

function hostedList(state: UiState, key: string): UiTurn[] {
  const found = state.hosted[key];
  if (found) return found;
  const created: UiTurn[] = [];
  state.hosted[key] = created;
  return created;
}

function failureSeen(state: UiState, event: ViewEvent): boolean {
  const requestId = event.request_id;
  if (!requestId) return false;
  if (state.failedRequests.has(requestId)) return true;
  state.failedRequests.add(requestId);
  return false;
}

function modelCatalogOf(value: unknown): ModelPlugin[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item): ModelPlugin[] => {
    if (!item || typeof item !== "object" || Array.isArray(item)) return [];
    const row = item as Record<string, unknown>;
    if (
      typeof row.capability !== "string" ||
      typeof row.card_id !== "string" ||
      typeof row.plugin !== "string" ||
      typeof row.provider !== "string" ||
      typeof row.interface !== "string" ||
      typeof row.model !== "string" ||
      typeof row.base_url !== "string" ||
      typeof row.api_key_env !== "string" ||
      !Array.isArray(row.changes) ||
      !row.changes.every((change) => typeof change === "string") ||
      !row.parameters ||
      typeof row.parameters !== "object" ||
      Array.isArray(row.parameters) ||
      typeof row.context_limit !== "number" ||
      typeof row.ready !== "boolean" ||
      (row.error !== null && typeof row.error !== "string")
    ) {
      return [];
    }
    return [
      {
        api_key_env: row.api_key_env,
        base_url: row.base_url,
        capability: row.capability,
        card_id: row.card_id,
        changes: row.changes,
        context_limit: row.context_limit,
        error: row.error,
        interface: row.interface,
        model: row.model,
        parameters: row.parameters as Record<string, unknown>,
        plugin: row.plugin,
        provider: row.provider,
        ready: row.ready,
      },
    ];
  });
}

function appendMessage(
  state: UiState,
  role: UiTurn["role"],
  text: string,
): UiTurn[] {
  return text
    ? [...state.turns, { id: createTurnId(role), role, text }]
    : state.turns;
}

function showCommandValue(
  state: UiState,
  event: ViewEvent,
  list = state.turns,
): void {
  const command = textOf(event.data.command);
  if (!command || command.startsWith("process start")) return;
  const value = event.data.value;
  if (value === undefined || value === null || value === 0) return;
  const text =
    typeof value === "string" ? value : JSON.stringify(value, null, 2);
  appendSystemTo(list, text);
}

function upsertProcess(
  state: UiState,
  id: string,
  capability: string,
  activity: UiProcess["activity"],
  instanceId?: string,
): void {
  const found = state.processes.find((process) => process.id === id);
  if (found) {
    if (capability) found.capability = capability;
    if (instanceId) found.instanceId = instanceId;
    found.activity = activity;
  } else {
    state.processes.push({ activity, capability, id, instanceId });
  }
}

function activityOf(value: unknown): UiProcess["activity"] {
  const activity = textOf(value);
  if (activity === "working" || activity === "busy") return "busy";
  if (activity === "sleeping" || activity === "waiting") return "waiting";
  return "away";
}

function modelContent(value: unknown): { reasoning: string; text: string } {
  const payload = typeof value === "string" ? parseJson(value) : value;
  if (payload && typeof payload === "object" && !Array.isArray(payload)) {
    const blocks = (payload as { blocks?: unknown }).blocks;
    if (Array.isArray(blocks)) {
      const content = blocks.reduce(
        (result, block) => {
          if (!block || typeof block !== "object" || Array.isArray(block))
            return result;
          const typed = block as { text?: unknown; type?: unknown };
          const text = textOf(typed.text);
          if (typed.type === "text") result.text.push(text);
          if (typed.type === "reasoning") result.reasoning.push(text);
          return result;
        },
        { reasoning: [] as string[], text: [] as string[] },
      );
      return {
        reasoning: content.reasoning.filter(Boolean).join("\n"),
        text: displayText(content.text.filter(Boolean).join("\n")),
      };
    }
  }
  const spoken = answerText(payload);
  if (spoken !== null) return { reasoning: "", text: displayText(spoken) };
  if (typeof value === "string") {
    return { reasoning: "", text: displayText(value) };
  }
  return {
    reasoning: "",
    text: value === undefined || value === null ? "" : JSON.stringify(value),
  };
}

function displayText(value: string): string {
  const stripped = stripHiddenReasoning(value);
  return answerText(stripped) ?? stripped;
}

function answerText(value: unknown): string | null {
  const payload = typeof value === "string" ? parseJson(value.trim()) : value;
  if (!payload || typeof payload !== "object" || Array.isArray(payload))
    return null;
  const page = payload as {
    body?: unknown;
    pointer?: unknown;
    state?: unknown;
  };
  if (
    page.state !== "continue" ||
    page.pointer !== "answer" ||
    typeof page.body !== "string"
  ) {
    return null;
  }
  return page.body;
}

function stripHiddenReasoning(value: string): string {
  return value
    .replace(
      /<\s*(think|analysis|reasoning)\b[^>]*>[\s\S]*?(?:<\s*\/\s*\1\s*>|$)/gi,
      "",
    )
    .replace(/<\s*\/?\s*(think|analysis|reasoning)\b[^>]*>/gi, "");
}

function parseJson(value: string): unknown {
  try {
    return JSON.parse(value);
  } catch {
    return value;
  }
}

function taskOf(event: ViewEvent, previous: UiTask[]): UiTask | null {
  if (event.pid === undefined) return null;
  const id = textOf(event.data.task_id);
  if (!id) return null;
  const registers = recordOf(event.data.registers);
  const pid = String(event.pid);
  const prior = previous.find((item) => item.id === id && item.pid === pid);
  return {
    changed: changedKeys(prior?.registers, registers),
    id,
    leader: event.data.leader === true,
    pc: textOf(event.data.pc) || "idle",
    pid,
    registers,
  };
}

function recordOf(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? { ...(value as Record<string, unknown>) }
    : {};
}

function changedKeys(
  previous: Record<string, unknown> | undefined,
  next: Record<string, unknown>,
): string[] {
  if (!previous) return [];
  const keys = new Set([...Object.keys(previous), ...Object.keys(next)]);
  return [...keys].filter((key) => stable(previous[key]) !== stable(next[key]));
}

function stable(value: unknown): string {
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

function directoryOf(data: Record<string, unknown>): ContextInstanceView[] {
  const instances = Array.isArray(data.instances) ? data.instances : [];
  return instances.flatMap((item) => {
    if (!item || typeof item !== "object") return [];
    const row = item as Record<string, unknown>;
    const requests = Array.isArray(row.requests) ? row.requests : [];
    return [
      {
        pid: typeof row.pid === "number" ? row.pid : Number(row.pid || 0),
        instanceId: textOf(row.instance_id),
        kernelEpoch: textOf(row.kernel_epoch),
        requests: requests.flatMap((request) => {
          if (!request || typeof request !== "object") return [];
          const value = request as Record<string, unknown>;
          const caller =
            value.caller && typeof value.caller === "object"
              ? (value.caller as Record<string, unknown>)
              : undefined;
          return [
            {
              requestId: textOf(value.request_id),
              taskIds: Array.isArray(value.task_ids)
                ? value.task_ids.map(textOf)
                : [],
              status: textOf(value.status),
              archive: textOf(value.archive),
              caller: caller
                ? {
                    pid:
                      typeof caller.pid === "number" ? caller.pid : undefined,
                    instanceId: textOf(caller.instance_id),
                    taskId: textOf(caller.task_id),
                    requestId: textOf(caller.request_id),
                  }
                : undefined,
            },
          ];
        }),
      },
    ];
  });
}

function textOf(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function errorText(value: unknown): string {
  if (value && typeof value === "object") {
    const error = value as { code?: unknown; message?: unknown };
    if (typeof error.message === "string") return error.message;
    if (typeof error.code === "string") return error.code;
  }
  return textOf(value);
}
