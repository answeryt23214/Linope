import { createHash } from "node:crypto";
import assert from "node:assert/strict";
import {
  copyFile,
  mkdir,
  mkdtemp,
  readFile,
  readdir,
  rm,
  writeFile,
} from "node:fs/promises";
import http from "node:http";
import { KernelClient } from "../capability/dist/file_system/client.js";
import { basename, dirname, join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { KernelService, kernelBinary } from "./kernel-service.mjs";
import { readLpFile, rewriteLp } from "../capability/scripts/lp.mjs";

const root = dirname(import.meta.dirname);
// Isolate the test under the shared LP module cache. No directory junctions
// or copies of the user installation are required for dependency resolution.
const temp = await mkdtemp(join(root, ".lp-cache", "scheduler-test-"));
const install = join(temp, "install");
const workspace = join(temp, "ws");
const scheduler = "context_scheduler.linope_scheduler";
const provider = "model.openai_chat_model";

async function prepare() {
  const binary = kernelBinary(root);
  await mkdir(workspace);
  await mkdir(join(install, "dist"), { recursive: true });
  await mkdir(join(install, "plugins"), { recursive: true });
  await mkdir(join(install, "capability"), { recursive: true });
  await copyFile(binary, join(install, "dist", basename(binary)));
  await mkdir(join(install, ".lp-cache"), { recursive: true });
  for (const name of await readdir(join(root, "plugins"))) {
    if (name.endsWith(".lp"))
      await copyFile(
        join(root, "plugins", name),
        join(install, "plugins", name),
      );
  }
  // Same implementation under another id, pinned by the test administrator.
  const policyPath = join(install, "plugins", "sandbox.policy.lp");
  await rewriteLp(policyPath, (p) => {
    p.descriptor.id = "test.policy";
    p.program["entry.js"] = Buffer.from(
      p.program["entry.js"]
        .toString()
        .replaceAll('"sandbox.policy"', '"test.policy"'),
    );
    return p;
  });
  const sha256 = createHash("sha256")
    .update(await readFile(policyPath))
    .digest("hex");
  await mkdir(join(workspace, ".linope"), { recursive: true });
  await writeFile(
    join(workspace, ".linope", "sandbox.json"),
    JSON.stringify({ provider: { id: "test.policy", sha256 } }),
  );
  const readerPath = join(install, "plugins", "tools.read.lp");
  await rewriteLp(readerPath, (parsed) => {
    parsed.descriptor.entry.command.splice(
      1,
      0,
      { arg: "--import" },
      { arg: new URL("./scheduler-read-gate.mjs", import.meta.url).href },
    );
    return parsed;
  });
  const serialPath = join(install, "plugins", "tools.serial_read.lp");
  await copyFile(readerPath, serialPath);
  await rewriteLp(serialPath, (p) => {
    p.descriptor.id = "tools.serial_read";
    p.descriptor.scheduling = { capacity: 1 };
    p.program["entry.js"] = Buffer.from(
      p.program["entry.js"]
        .toString()
        .replaceAll('"tools.read"', '"tools.serial_read"'),
    );
  });
  return (await readLpFile(readerPath)).descriptor;
}

const modelRequests = [];
const server = http.createServer(async (req, res) => {
  let body = "";
  for await (const chunk of req) body += chunk;
  const { messages } = JSON.parse(body);
  modelRequests.push(messages);
  const last = messages.at(-1);
  const message = { role: "assistant", content: "done " + last.content };
  const call = (id, name, args) => {
    message.content = null;
    message.tool_calls = [
      {
        type: "function",
        id,
        function: { name, arguments: JSON.stringify(args) },
      },
    ];
  };
  if (last.content === "slow-turn")
    call("launch", "process_start", { capability: "tools.read" });
  if (last.tool_call_id === "launch")
    call("held-read", "read", {
      pid: JSON.parse(last.content).processes[0].pid,
      file_path: "hold-model.txt",
      with_model: true,
    });
  if (last.tool_call_id === "held-read") message.content = "slow-answer";
  res.writeHead(200, { "content-type": "application/json" });
  res.end(
    JSON.stringify({
      id: "mock",
      object: "chat.completion",
      choices: [
        {
          index: 0,
          message,
          finish_reason: message.tool_calls ? "tool_calls" : "stop",
        },
      ],
    }),
  );
});

async function until(label, probe, timeout = 20_000) {
  const end = performance.now() + timeout;
  do {
    const result = await probe();
    if (result) return result;
    await delay(40);
  } while (performance.now() < end);
  assert.fail(`Timed out: ${label}`);
}

async function gateDirs() {
  const dirs = [install];
  const cache = join(install, ".lp-cache");
  try {
    for (const name of await readdir(cache)) dirs.push(join(cache, name));
  } catch {
    /* cache appears after the first launch */
  }
  return dirs;
}
const entered = (name, command) =>
  Promise.race([
    until(
      `read ${name}`,
      async () => {
        for (const dir of await gateDirs()) {
          const found = (await readdir(dir)).find((f) =>
            f.startsWith(`hold-${name}.txt.entered.`),
          );
          if (found) return found.split(".").at(-1);
        }
      },
      150_000,
    ),
    command.then((value) =>
      assert.fail(`Read ${name} returned before release: ${value}`),
    ),
  ]);
const release = async (name) => {
  for (const dir of await gateDirs())
    await writeFile(join(dir, `hold-${name}.txt.release`), "");
};

async function check(service, peer) {
  const snapshot = () => peer.client.call("kernel.snapshot", {}, 45_000);
  const readers = async () =>
    (await snapshot()).processes.filter((p) => p.capability === "tools.read");
  const command = (request_id, ...argv) => {
    console.log("RUN scheduler:", request_id);
    const result = service.call("command.execute", { argv, request_id });
    // A concurrent command can fail before its gate is observed or during teardown.
    result.catch(() => {});
    return result;
  };
  const cancel = (request_id) =>
    peer.client.call("kernel.cancel", { request_id }, 45_000);
  await command(
    "memory",
    "memory",
    "backend",
    "local",
    "--path",
    "memory-store",
  );
  await writeFile(
    join(workspace, "test.env"),
    "OPENAI_API_KEY=local-test-key\n",
  );
  await command("env", "load", "env", "test.env");
  const model = [
    "model",
    "use",
    provider,
    "--change",
    `base_url=http://127.0.0.1:${server.address().port}`,
    "--change",
    "stream=false",
  ];
  await command("configure", ...model);
  const before = await snapshot();
  // This topic passes command parsing but fails provider initialization.
  await assert.rejects(
    command("bad-card", ...model, "--change", "invalid_test_topic=1"),
    /exited|ready|topic|startup|启动/i,
  );
  const after = await snapshot();
  assert.deepEqual(after.model, before.model);
  assert.deepEqual(after.processes, before.processes);
  // Drain between scenarios so verbose progress cannot overflow the event ring.
  const events = [];
  let seq = after.seq;
  const collect = async () => {
    const page = await peer.call("kernel.events", { seq });
    assert(!page.need_snapshot, "Missed scheduler events");
    events.push(...page.events);
    seq = events.at(-1)?.seq ?? seq;
  };
  const {
    processes: [queryProcess],
  } = await command("scheduler", "process", "start", scheduler);
  const query = (id, marker) =>
    command(
      id,
      "load",
      "tool",
      String(queryProcess.pid),
      "--",
      JSON.stringify({ question: "相同问题", extra_prompt: marker }),
    );
  const history = async () =>
    (await snapshot()).history[queryProcess.pid]?.items ?? [];
  const [one, two] = await Promise.all([
    query("query-a", "PROMPT_A"),
    query("query-b", "PROMPT_B"),
  ]);
  assert.match(one[0].content, /PROMPT_A/);
  assert.doesNotMatch(one[0].content, /PROMPT_B/);
  assert.match(two[0].content, /PROMPT_B/);
  assert.doesNotMatch(two[0].content, /PROMPT_A/);
  assert(
    !(await history()).some((row) => String(row.content).includes("相同问题")),
  );
  assert.deepEqual(await readers(), []);
  const {
    processes: [target],
  } = await command("read-caller", "process", "start", "tools.read");
  const pid = target.pid;
  const send = (id, file) =>
    command(
      id,
      "load",
      "tool",
      String(pid),
      "--",
      JSON.stringify({ file_path: file + ".txt" }),
    );
  const primary = await readers();
  assert.equal(primary.length, 1);
  assert(primary[0].ready && !primary[0].service);
  const first = send("first", "hold-first");
  const worker = await entered("first", first);
  const second = send("second", "hold-second");
  const discard = send("discard", "hold-cancel");
  assert.equal(await entered("second", second), worker);
  assert.equal(await entered("cancel", discard), worker);
  const keep = send("keep", "hold-keep");
  assert.equal(await entered("keep", keep), worker);
  const active = (await snapshot()).running.filter((r) => r.pid === pid);
  assert.equal(active.length, 4);
  assert.equal(new Set(active.map((row) => row.task_id)).size, 4);
  assert(
    active.every(
      (row) => row.task_id && row.instance_id === target.instance_id,
    ),
  );
  assert.deepEqual(await readers(), primary);
  console.log(
    "Simultaneous reads",
    pid,
    active.map((row) => row.task_id),
  );
  await cancel("discard");
  await release("cancel");
  await assert.rejects(discard, /cancel|取消/i);
  await release("second");
  assert.match(await second, /PROOF_SECOND/);
  const third = await query("third", "PROMPT_C");
  assert.match(third[0].content, /PROMPT_C/);
  assert.doesNotMatch(third[0].content, /PROMPT_[AB]/);
  await release("keep");
  await release("first");
  assert.match(await keep, /PROOF_KEEP/);
  assert.match(await first, /PROOF_FIRST/);
  assert.match(await send("again", "again"), /PROOF_AGAIN/);
  assert.deepEqual(await readers(), primary);
  await collect();

  // A serial test LP has two live instances. Only the specified one may run.
  const {
    processes: [manual],
  } = await command(
    "manual",
    "process",
    "start",
    "tools.serial_read",
    "--count",
    "2",
  );
  const serial = async () =>
    (await snapshot()).processes.filter(
      (p) => p.capability === "tools.serial_read",
    );
  const initial = await serial();
  assert.equal(initial.length, 2);
  await assert.rejects(
    command("group", "service", "start", ...initial.map((p) => String(p.pid))),
    /Cannot group/,
  );
  await assert.rejects(
    command("no_pid", "load", "tool", "tools.read", "--", "{}"),
  );
  const pinned = (id, file_path) =>
    command(
      id,
      "load",
      "tool",
      String(manual.pid),
      "--",
      JSON.stringify({ file_path }),
    );
  const held = pinned("held", "hold-pinned.txt");
  await entered("pinned", held);
  await assert.rejects(
    service.client.call(
      "command.execute",
      {
        argv: [
          "load",
          "tool",
          String(manual.pid),
          "--",
          '{"file_path":"skipped.txt"}',
        ],
        request_id: "expired",
        deadline_ms: Date.now() + 500,
      },
      45_000,
    ),
    /expired|timed out|cancel|取消/i,
  );
  const queued = pinned("queued", "queued.txt");
  const skipped = pinned("skipped", "skipped.txt");
  await until("both pinned calls waiting", async () => {
    const { running } = await snapshot();
    return ["queued", "skipped"].every((id) =>
      running.some(
        (r) =>
          r.request_id === id && r.pid === manual.pid && r.state === "waiting",
      ),
    );
  });
  await cancel("skipped");
  await assert.rejects(skipped, /cancel|取消/i);
  assert.deepEqual(await serial(), initial);
  await collect();
  assert(
    !events.some((e) => e.kind === "turn.started" && e.request_id === "queued"),
  );
  await release("pinned");
  assert.match(await held, /PROOF_PINNED/);
  assert.match(await queued, /PROOF_QUEUED/);
  const doomed = pinned("doomed", "hold-exit.txt");
  await entered("exit", doomed);
  const stranded = pinned("stranded", "queued.txt");
  await until("wait before exit", async () =>
    (await snapshot()).running.some(
      (r) => r.request_id === "stranded" && r.state === "waiting",
    ),
  );
  await command("stop-manual", "process", "stop", String(manual.pid));
  await assert.rejects(stranded, /exit|cancel/i);
  await assert.rejects(doomed, /exit|cancel/i);
  assert.deepEqual(
    await serial(),
    initial.filter((p) => p.pid !== manual.pid),
  );

  assert.deepEqual(await readers(), primary);
  assert.equal(modelRequests.length, 0);
  assert(
    !(await history()).some((row) => String(row.content).includes("相同问题")),
  );
  assert.deepEqual((await snapshot()).running, []);
  await collect();
  assert.deepEqual(
    events
      .filter((e) => e.kind === "turn.started" && e.request_id === "queued")
      .map((e) => e.instance_id),
    [manual.instance_id],
  );
  for (const id of [
    "first",
    "second",
    "third",
    "discard",
    "keep",
    "queued",
    "skipped",
    "expired",
    "again",
  ]) {
    const terminal = events.filter(
      (e) =>
        e.request_id === id && /^command\.(completed|failed)$/.test(e.kind),
    );
    assert.deepEqual(
      terminal.map((e) => e.kind),
      [
        ["discard", "skipped", "expired"].includes(id)
          ? "command.failed"
          : "command.completed",
      ],
      id,
    );
  }
  assert(
    !events.some(
      (e) =>
        e.kind === "turn.started" &&
        ["skipped", "expired"].includes(e.request_id),
    ),
  );

  // One model core must serve other Tasks while the first Task waits for a tool.
  const withModel = (pid, id) =>
    command(
      id,
      "load",
      "tool",
      String(pid),
      "with",
      "model",
      "chat/message",
      "--",
      id,
    );
  assert.equal((await snapshot()).model.cores, 1);
  const slow = withModel(queryProcess.pid, "slow-turn");
  await entered("model", slow);
  const owner = (await snapshot()).running.find(
    (r) => r.request_id === "slow-turn",
  );
  assert(owner?.task_id && owner.instance_id === queryProcess.instance_id);
  const other = (await command("other-context", "process", "start", scheduler))
    .processes[0];
  const fast = await withModel(other.pid, "foreign-turn");
  assert.match(JSON.stringify(fast), /done foreign-turn/);
  assert.doesNotMatch(
    JSON.stringify(modelRequests.at(-1)),
    /slow-turn|PROOF_MODEL/,
  );
  const sibling = await withModel(queryProcess.pid, "sibling-turn");
  assert.match(JSON.stringify(sibling), /done sibling-turn/);
  assert.doesNotMatch(
    JSON.stringify(modelRequests.at(-1)),
    /slow-turn|foreign-turn/,
  );
  assert.equal(
    (await snapshot()).running.find((r) => r.request_id === "slow-turn")
      ?.task_id,
    owner.task_id,
  );
  await release("model");
  assert.match(JSON.stringify(await slow), /slow-answer/);
  assert.match(modelRequests.at(-1).at(-1).content, /PROOF_MODEL/);
  assert.doesNotMatch(
    JSON.stringify(modelRequests.at(-1)),
    /sibling-turn|foreign-turn/,
  );
  assert.deepEqual(
    (await history()).filter((r) => r.kind !== "system").map((r) => r.content),
    ["sibling-turn", "done sibling-turn", "slow-turn", "slow-answer"],
  );
  assert.deepEqual((await snapshot()).running, []);
}

let service, peer;
try {
  const reader = await prepare();
  for (const name of [
    "hold-first",
    "hold-second",
    "hold-cancel",
    "hold-keep",
    "again",
    "hold-pinned",
    "hold-exit",
    "hold-model",
    "queued",
    "skipped",
  ]) {
    await writeFile(
      join(workspace, name + ".txt"),
      "PROOF_" + name.replace("hold-", "").toUpperCase(),
    );
  }
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  service = new KernelService({ install, workspace, Client: KernelClient });
  peer = new KernelService({ install, workspace, Client: KernelClient });
  await service.connect();
  await peer.connect({ start: false });
  await check(service, peer);
  assert.deepEqual(reader.scheduling, { thread_safe: true });
  assert.equal(
    reader.resources.find((r) => r.alias === "workspace").share,
    true,
  );
  console.log(
    "PASS model rollback, isolated queries, four same-PID reads, pinned queue, cancellation and target exit",
  );
} finally {
  await service?.client?.call("kernel.stop", {}, 3000).catch(() => {});
  service?.close();
  peer?.close();
  await new Promise((resolve) => server.close(resolve));
  await rm(temp, { recursive: true, force: true, maxRetries: 10 });
}
