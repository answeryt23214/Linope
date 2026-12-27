import { loopAppId, routeDraft } from "./route.ts";
import {
  appendLoopUser,
  appendUserTurn,
  bindRequest,
  cancellationTargets,
  currentWindowLines,
  dequeueConversation,
  enqueueConversation,
  estimateTokens,
  hostedMessages,
  initialUiState,
  forKernelEpoch,
  occupiedTokens,
  openConversation,
  reduceViewEvent,
} from "./state.ts";
import type { ViewEvent } from "./state.ts";

function event(kind: string, data: Record<string, unknown>, extra: Partial<ViewEvent> = {}): ViewEvent {
  return {
    data,
    kind,
    seq: 1,
    version: 1,
    ...extra,
  };
}

const loops = { "loop:context_scheduler": "context_scheduler", "tool:read": "" };

const closed = routeDraft(null, { "loop:context_scheduler": "context_scheduler" });
if (closed.kind !== "choose") throw new Error("a closed tool must ask where the sentence goes");

const selected = routeDraft("loop:context_scheduler", { "loop:context_scheduler": "context_scheduler" });
if (selected.kind !== "loop" || selected.capability !== "context_scheduler") {
  throw new Error("an open linope window must stay on that loop");
}
if (loopAppId(loops) !== "loop:context_scheduler") throw new Error("linope app id was not found");

let state = appendUserTurn(initialUiState(), "普通对话");
state = reduceViewEvent(state, event("model.delta", { text: "聊天回复" }));
if (state.turns.map((item) => item.text).join("") !== "普通对话聊天回复") {
  throw new Error("chat text did not stay in the conversation");
}
if (Object.keys(state.hosted).length !== 0) throw new Error("chat text leaked into a loop");

state = appendLoopUser(state, { capability: "context_scheduler", text: "搜索天气" });
state = reduceViewEvent(
  state,
  event("process.started", { capability: "context_scheduler" }, { pid: 20 }),
);
state = reduceViewEvent(
  state,
  event("model.delta", { text: "晴" }, { pid: 20 }),
);
state = reduceViewEvent(
  state,
  event("task.step", {
    leader: true,
    pc: "wait_tool",
    registers: { question: "搜索天气", tool: "search" },
    task_id: "20",
  }, { pid: 20 }),
);
state = reduceViewEvent(
  state,
  event("task.step", {
    leader: false,
    pc: "wait_tool",
    registers: { tool: "read", path: "note.txt" },
    task_id: "20.2",
  }, { pid: 20 }),
);

const messages = hostedMessages(state, "context_scheduler", "20").map((item) => item.text);
if (messages.join("") !== "搜索天气晴") throw new Error(`loop text went to the wrong place: ${messages.join("|")}`);
if (state.turns.some((item) => item.text.includes("搜索天气") || item.text.includes("晴"))) {
  throw new Error("loop text leaked into the conversation");
}

const leader = state.tasks.find((task) => task.id === "20");
const reader = state.tasks.find((task) => task.id === "20.2");
if (leader?.registers.tool !== "search" || leader.registers.question !== "搜索天气") {
  throw new Error("leader registers were not stored");
}
if (reader?.registers.path !== "note.txt" || "question" in (reader?.registers ?? {})) {
  throw new Error("task registers were mixed");
}

let parallel = openConversation(
  initialUiState(),
  {
    awaiting: true,
    capability: "context_scheduler",
    createRequestId: "create-1",
    id: "c1",
    pid: "",
    queue: [],
  },
  "甲",
);
parallel = reduceViewEvent(
  parallel,
  event("process.started", { capability: "context_scheduler" }, { pid: 20, request_id: "create-1" }),
);
parallel = openConversation(parallel, {
  awaiting: false,
  capability: "context_scheduler",
  createRequestId: "create-2",
  id: "c2",
  pid: "",
  queue: [],
});
parallel = appendLoopUser(parallel, { capability: "context_scheduler", conversationId: "c2", text: "乙" });
parallel = reduceViewEvent(
  parallel,
  event("process.started", { capability: "context_scheduler" }, { pid: 21, request_id: "create-2" }),
);
parallel = reduceViewEvent(parallel, event("model.delta", { text: "二" }, { pid: 21 }));
parallel = reduceViewEvent(parallel, event("model.delta", { text: "一" }, { pid: 20 }));
const firstConversation = hostedMessages(parallel, "context_scheduler", "20").map((item) => item.text).join("");
const secondConversation = hostedMessages(parallel, "context_scheduler", "21").map((item) => item.text).join("");
if (firstConversation !== "甲一") throw new Error(`first conversation mixed: ${firstConversation}`);
if (secondConversation !== "乙二") throw new Error(`second conversation mixed: ${secondConversation}`);
const firstWindow = parallel.conversations.find((item) => item.id === "c1");
const secondWindow = parallel.conversations.find((item) => item.id === "c2");
if (!firstWindow || !secondWindow) throw new Error("the two conversations were not kept");
if (currentWindowLines(parallel, firstWindow).join("") !== "甲一") {
  throw new Error("the first window took another conversation");
}
if (currentWindowLines(parallel, secondWindow).join("") !== "乙二") {
  throw new Error("the second window took another conversation");
}
if (currentWindowLines(parallel, null).length !== 0) {
  throw new Error("the main chat took a loop conversation");
}
if (estimateTokens("") !== 0 || estimateTokens("abcd") !== 1 || estimateTokens("abcde") !== 2) {
  throw new Error("token estimate drifted from the kernel length rule");
}
if (occupiedTokens("系统", ["甲", "一"]) !== estimateTokens("系统") + estimateTokens("甲") + estimateTokens("一")) {
  throw new Error("occupied tokens summed the pieces together before counting");
}
const duplicated = initialUiState();
duplicated.turns = [{ id: "main", role: "user", text: "主对话" }];
duplicated.hosted = {
  "conversation:c1": [{ id: "same", role: "user", text: "甲" }],
  "20": [
    { id: "same", role: "user", text: "甲" },
    { id: "note", role: "system", text: "进度" },
    { id: "err", role: "error", text: "坏了" },
    { id: "reply", role: "assistant", text: "一" },
  ],
  "21": [{ id: "other", role: "user", text: "乙" }],
};
if (currentWindowLines(duplicated, { id: "c1", pid: "20" }).join("|") !== "甲|一") {
  throw new Error("one window counted an error, a note, a duplicate, or another pid");
}
if (currentWindowLines(duplicated, null).join("|") !== "主对话") {
  throw new Error("the main chat counted a loop window");
}

parallel = enqueueConversation(parallel, "c1", "丙");
parallel = enqueueConversation(parallel, "c1", "丁");
const queued = parallel.conversations.find((item) => item.id === "c1");
if (queued?.queue.join(",") !== "甲,丙,丁") throw new Error(`queue order: ${queued?.queue.join(",")}`);
parallel = dequeueConversation(parallel, "c1");
parallel = dequeueConversation(parallel, "c1");
const remaining = parallel.conversations.find((item) => item.id === "c1");
if (remaining?.queue.join(",") !== "丁") throw new Error(`dequeue order: ${remaining?.queue.join(",")}`);

const quiet = reduceViewEvent(
  parallel,
  event("command.completed", { command: "list", result: null }, { request_id: "listed" }),
);
if (quiet.turns.length !== 0) throw new Error("an empty command completion was shown");

let mixed = openConversation(
  initialUiState(),
  {
    awaiting: true,
    capability: "context_scheduler",
    createRequestId: "create-1",
    id: "c1",
    pid: "",
    queue: [],
  },
  "甲",
);
mixed = reduceViewEvent(
  mixed,
  event("process.started", { capability: "context_scheduler" }, { pid: 20, request_id: "create-1" }),
);
mixed = bindRequest(mixed, "req-a", "c1");
mixed = dequeueConversation(mixed, "c1");
mixed = reduceViewEvent(
  mixed,
  event("turn.started", {}, { pid: 20, request_id: "req-a", turn_id: "turn-a" }),
);
mixed = reduceViewEvent(
  mixed,
  event("model.reasoning.delta", { text: "想一" }, { pid: 20, request_id: "req-a", turn_id: "turn-a" }),
);
mixed = appendLoopUser(mixed, { capability: "context_scheduler", conversationId: "c1", pid: "20", text: "乙" });
mixed = bindRequest(mixed, "req-b", "c1");
mixed = reduceViewEvent(
  mixed,
  event("turn.started", {}, { pid: 20, request_id: "req-b", turn_id: "turn-b" }),
);
mixed = reduceViewEvent(
  mixed,
  event("model.reasoning.delta", { text: "想二" }, { pid: 20, request_id: "req-a", turn_id: "turn-a" }),
);
mixed = reduceViewEvent(
  mixed,
  event("model.delta", { text: "答乙" }, { pid: 20, request_id: "req-b", turn_id: "turn-b" }),
);

const midway = hostedMessages(mixed, "context_scheduler", "20");
if (midway.map((item) => item.text).join("|") !== "甲||乙|答乙") {
  throw new Error(`interleaved text moved: ${midway.map((item) => item.text).join("|")}`);
}
if (midway[1]?.reasoning !== "想一想二" || midway[1]?.turnId !== "turn-a") {
  throw new Error(`first turn lost its reasoning: ${midway[1]?.reasoning}`);
}
if (midway[3]?.turnId !== "turn-b" || (midway[3]?.reasoning ?? "").includes("想")) {
  throw new Error(`second turn took the first turn's reasoning: ${midway[3]?.reasoning ?? ""}`);
}
const stillRunning = mixed.conversations.find((item) => item.id === "c1");
if (!stillRunning?.awaiting) throw new Error("the conversation dropped its running flag while another turn was open");

mixed = reduceViewEvent(
  mixed,
  event("turn.completed", { result: "答甲" }, { pid: 20, request_id: "req-a", turn_id: "turn-a" }),
);
const oneLeft = mixed.conversations.find((item) => item.id === "c1");
if (!oneLeft?.awaiting) throw new Error("the conversation stopped while the second turn was still running");
mixed = reduceViewEvent(
  mixed,
  event("turn.completed", { result: "答乙" }, { pid: 20, request_id: "req-b", turn_id: "turn-b" }),
);

const finished = hostedMessages(mixed, "context_scheduler", "20");
if (finished.map((item) => item.text).join("|") !== "甲|答甲|乙|答乙") {
  throw new Error(`finished text moved: ${finished.map((item) => item.text).join("|")}`);
}
if (finished[1]?.reasoning !== "想一想二") {
  throw new Error(`finished reasoning moved: ${finished[1]?.reasoning}`);
}
if ((finished[3]?.reasoning ?? "").includes("想")) {
  throw new Error("the second answer kept the first turn's reasoning");
}
const settled = mixed.conversations.find((item) => item.id === "c1");
if (settled?.awaiting) throw new Error("the conversation stayed running after both turns finished");

let capability = reduceViewEvent(
  initialUiState(),
  event("action.accepted", { action: "capability.call" }, { request_id: "cap-1" }),
);
capability = reduceViewEvent(
  capability,
  event(
    "command.completed",
    { command: 'load tool 3 -- {"path":"."}', result: '{"success":true,"entries":[]}' },
    { request_id: "cap-1" },
  ),
);
capability = reduceViewEvent(
  capability,
  event(
    "action.failed",
    { action: "capability.call", error: { message: "没有完成" } },
    { request_id: "cap-1" },
  ),
);
if (capability.turns.length !== 0) throw new Error("a capability call was written into the chat");

const receipt = '{"state":"continue","pointer":"answer","body":"你好！有什么我可以帮你的吗？"}';
let shown = appendLoopUser(initialUiState(), { capability: "context_scheduler", text: "你好" });
shown = reduceViewEvent(shown, event("process.started", { capability: "context_scheduler" }, { pid: 30 }));
shown = reduceViewEvent(
  shown,
  event("turn.completed", { result: receipt }, { pid: 30, turn_id: "turn-answer" }),
);
const bubble = hostedMessages(shown, "context_scheduler", "30").map((item) => item.text);
if (bubble.join("|") !== "你好|你好！有什么我可以帮你的吗？") {
  throw new Error(`the answer receipt stayed wrapped: ${bubble.join("|")}`);
}

let hubDown = reduceViewEvent(
  initialUiState(),
  event("turn.started", {}, { pid: 30, turn_id: "turn-hub" }),
);
const hubStatus = hubDown.status;
hubDown = reduceViewEvent(
  hubDown,
  event(
    "agent.error",
    { kind: "agent.error", text: "MCPHub is not running" },
    { pid: 30, turn_id: "turn-hub" },
  ),
);
if (hubDown.status !== hubStatus) throw new Error("a hub notice ended the conversation");
if (!hubDown.activeTurns.has("turn-hub")) throw new Error("a hub notice dropped the open turn");
const hubLines = hostedMessages(hubDown, "context_scheduler", "30");
if (hubLines.length !== 1 || hubLines[0]?.role !== "error" || hubLines[0]?.text !== "MCPHub is not running") {
  throw new Error(`the hub failure was not shown: ${hubLines.map((item) => item.text).join("|")}`);
}
hubDown = reduceViewEvent(
  hubDown,
  event("turn.completed", { result: "你好，我们聊吧。" }, { pid: 30, turn_id: "turn-hub" }),
);
const afterHub = hostedMessages(hubDown, "context_scheduler", "30").map((item) => `${item.role}:${item.text}`);
if (afterHub.join("|") !== "error:MCPHub is not running|assistant:你好，我们聊吧。") {
  throw new Error(`the turn stopped after the hub failure: ${afterHub.join("|")}`);
}

// A new kernel may give a new process the exact same numeric PID.
const oldKernel = forKernelEpoch(parallel, "old");
const live = openConversation(oldKernel, {
  id:"old-window",pid:"1",instanceId:"old-1",capability:"demo",
  createRequestId:"",queue:["unsent"],awaiting:true,
});
live.hosted["1"] = [{id:"private",role:"user",text:"private"}];
live.activeTurns.set("old-job","1");
if (forKernelEpoch(live,"old") !== live) throw new Error("Same epoch lost pending turns");
const fresh = forKernelEpoch(live,"new");
if (fresh.hosted["1"] || fresh.activeTurns.size || fresh.conversations.length || fresh.requestConversation.size)
  throw new Error("Restart inherited a conversation, queued message or active request");
const reconnected = reduceViewEvent(fresh,event("process.started",{capability:"demo"},{pid:1,instance_id:"new-1"}));
if (reconnected.processes[0].instanceId !== "new-1") throw new Error("Instance changed during reconnect");

const snapshot = {
  epoch: "same", seq: 15, workspace: "work",
  processes: [{ pid: 20, instance_id: "current", capability: "context_scheduler", ready: true }],
  history: { "20": { items: [{ kind: "user", content: "旧问题" }, { kind: "model", content: "已完成" }] } },
  running: [
    { pid: 20, request_id: "a", instance_id: "current", text: "同题", task_id: "20.a", pc: "wait_tool" },
    { pid: 20, request_id: "b", text: "同题", state: "waiting" },
    { pid: 20, request_id: "gone", instance_id: "previous", text: "过期" },
  ],
};
let restored = reduceViewEvent(initialUiState(), { kind: "kernel.snapshot", data: snapshot });
if (restored.hosted["20"].map(t => t.text).join("|") !== "旧问题|已完成|同题|同题" ||
    restored.running.get("a")?.pc !== "wait_tool" || restored.running.get("b")?.state !== "waiting")
  throw new Error("snapshot lost history, running questions or task state");
if (cancellationTargets(restored, "20", "b").join() !== "b" ||
    cancellationTargets(restored, "21", "b").length || cancellationTargets(restored, "20").join() !== "a,b")
  throw new Error("cancellation crossed a request or PID boundary");
const receive = (kind: string, id: string, data: Record<string, unknown>, seq: number) => {
  restored = reduceViewEvent(restored, { kind, request_id: id, data, seq });
};
receive("model.delta", "a", { text: "stale" }, 15);
receive("turn.started", "b", { text: "同题" }, 16);
receive("process.progress", "a", { text: "call · a-1" }, 17);
receive("capability.notice", "b", { kind: "agent.progress", text: "旧进度" }, 18);
receive("model.reasoning.delta", "a", { text: "想甲" }, 19);
receive("model.delta", "b", { text: "乙" }, 20);
receive("model.delta", "a", { text: "甲" }, 21);
const nextPage = { ...snapshot, seq: 21 };
for (let i = 0; i < 2; i++)
  restored = reduceViewEvent(restored, { kind: "kernel.snapshot", data: nextPage });
const liveRows = restored.hosted["20"];
if (liveRows.map(t => t.requestId ?? "-").join() !== "-,-,a,a,a,b,b,b" ||
    !liveRows[3].text.includes("call") || !liveRows[3].text.includes("a-1") ||
    liveRows[4].reasoning !== "想甲" || liveRows[4].text !== "甲" ||
    liveRows[6].text !== "旧进度" || liveRows[7].text !== "乙")
  throw new Error("request progress, streams or prompts duplicated on reconnect");
receive("command.failed", "a", { error: "Cancelled" }, 22);
receive("action.failed", "a", { error: "Cancelled" }, 23);
receive("model.delta", "a", { text: "late" }, 24);
if (cancellationTargets(restored, "20").join() !== "b" || !restored.conversations[0].awaiting ||
    restored.hosted["20"].filter(t => t.stream).map(t => t.requestId).join() !== "b")
  throw new Error("cancelling one request stopped its sibling or left a stale stream");
receive("command.completed", "b", { result: "答乙" }, 25);
receive("turn.completed", "b", { result: "答乙" }, 26);
const afterCancel = restored.hosted["20"];
if (restored.activeTurns.size || restored.conversations[0].awaiting || restored.turns.length ||
    afterCancel.filter(t => t.role === "error").length !== 1 || afterCancel[5].requestId !== "a" ||
    afterCancel.filter(t => t.text === "答乙").length !== 1)
  throw new Error("terminal events duplicated or escaped their request");
restored = reduceViewEvent(restored, {
  kind: "kernel.snapshot", data: { ...snapshot, seq: 27, running: [{ request_id: "standalone", text: "独立" }] },
});
if (restored.hosted["20"].length !== 2 || restored.turns[0]?.requestId !== "standalone" ||
    cancellationTargets(restored, "20").length)
  throw new Error("reconnect retained stale live requests or misplaced a PID-less request");

console.log("task routing checks passed");

for (const capability of ["context_scheduler", "context_scheduler.linope_scheduler"]) {
  const open = reduceViewEvent(initialUiState(), event("process.started", { capability }, { pid: 88 }));
  const query = reduceViewEvent(open, event("command.completed",
    { result: [{ role: "user", content: "history" }] }, { pid: 88, request_id: "query" }));
  const turn = { pid: 88, request_id: "auto" };
  const stream = reduceViewEvent(query, event("model.delta", { text: "中间内容" }, turn));
  const done = reduceViewEvent(stream, event("command.completed", {
    result: { type: "model_turn", blocks: [{ type: "text", text: "最终回答" }] }
  }, turn));
  const replies = done.hosted["88"].filter(t => t.role === "assistant");
  if (replies.length !== 1 || replies[0].text !== "最终回答")
    throw new Error("Expected only the final model answer");
  const result = query.hosted["88"]?.at(-1);
  if (result?.role !== "system" || !result.text.includes("history"))
    throw new Error("Context query was not displayed as a system result");
}
