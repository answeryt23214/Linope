import { KernelClient } from "../capability/dist/file_system/client.js";
import { bindDependencies } from "../capability/dist/file_system/dependencies.js";
import { createHash } from "node:crypto";
import { mkdir } from "node:fs/promises";
import assert from "node:assert/strict";
import { mkdtemp, writeFile, readFile, readdir } from "node:fs/promises";
import { join, dirname } from "node:path";
import { tmpdir } from "node:os";
import { fileURLToPath } from "node:url";
import http from "node:http";
import { spawn } from "node:child_process";
import { KernelService } from "./kernel-service.mjs";
const install = dirname(dirname(fileURLToPath(import.meta.url)));
const workspace = await mkdtemp(join(tmpdir(), "linope-e2e-"));
const providerId = "sandbox.policy";
await mkdir(join(workspace, ".linope"), { recursive: true });
const sha256 = createHash("sha256")
  .update(await readFile(join(install, "plugins", providerId + ".lp")))
  .digest("hex");
await writeFile(
  join(workspace, ".linope", "sandbox.json"),
  JSON.stringify({ provider: { id: providerId, sha256 } }),
);
await writeFile(join(workspace, "hello.txt"), "Linope proof");
await writeFile(
  join(workspace, "test.env"),
  "OPENAI_API_KEY=local-test-secret\n",
);
const requests = [];
const server = http.createServer(async (req, res) => {
  if (req.method !== "POST") {
    res.writeHead(404).end();
    return;
  }
  let body = "";
  for await (const chunk of req) body += chunk;
  const input = JSON.parse(body);
  requests.push(input);
  const message = { role: "assistant", content: "你好，Linope" };
  const last = input.messages.at(-1);
  const tool = (name, args, id) => ({
    type: "function",
    id,
    function: { name, arguments: JSON.stringify(args) },
  });
  if (last.role === "user" && last.content.startsWith("large-read ")) {
    const pid = Number(last.content.split(" ")[1]);
    message.tool_calls = ["hello.txt", "B.txt", "rules.md"].map(
      (file_path, i) =>
        tool(
          "read",
          { pid, with_model: true, file_path, limit: 10000 },
          "parallel-" + i,
        ),
    );
  } else if (last.role === "user" && last.content === "recall-line") {
    const catalog = input.messages.find(
      (m) =>
        typeof m.content === "string" &&
        m.content.startsWith('{"previous_tool_results":'),
    );
    const entry =
      catalog &&
      JSON.parse(catalog.content).previous_tool_results.find(
        (e) => e.source === "B.txt",
      );
    if (entry)
      message.tool_calls = [
        tool(
          entry.tool,
          {
            pid: entry.pid,
            selector: entry.selector,
            version: entry.version,
            start: 9000,
            end: 9000,
          },
          "read-old-line",
        ),
      ];
  } else if (last.role === "user" && last.content === "native-start") {
    message.tool_calls = [
      tool("process_start", { capability: "tools.read" }, "start"),
    ];
  } else if (last.role === "user" && last.content === "native-writer") {
    message.tool_calls = [
      tool("process_start", { capability: "tools.write" }, "writer"),
    ];
  } else if (
    last.role === "user" &&
    last.content.startsWith("native-foreign ")
  ) {
    const pid = Number(last.content.split(" ")[1]);
    message.tool_calls = [
      tool("process_list", {}, "foreign-list"),
      tool("ping", { pid }, "foreign-ping"),
      tool(
        "read",
        { pid, file_path: "hello.txt", with_model: true },
        "foreign-read",
      ),
    ];
  } else if (last.tool_call_id === "start") {
    message.tool_calls = [tool("process_list", {}, "list")];
  } else if (last.tool_call_id === "list") {
    const pid = JSON.parse(last.content).find(
      (p) => p.capability === "tools.read",
    )?.pid;
    message.tool_calls = [
      tool("read", { pid, with_model: true, file_path: "hello.txt" }, "read1"),
      tool(
        "read",
        { pid, with_model: true, file_path: "from-command.txt" },
        "read3",
      ),
      tool("read", { pid, with_model: true, file_path: "rules.md" }, "read4"),
      tool(
        "read",
        { pid, with_model: false, file_path: "hidden.txt" },
        "read2",
      ),
    ];
  } else if (last.role === "user" && last.content.startsWith("native-check ")) {
    const [, selected, write] = last.content.split(" ").map(Number);
    message.tool_calls = [
      tool(
        "read",
        { pid: selected, with_model: true, file_path: "hello.txt" },
        "valid",
      ),
      tool("read", { with_model: true, file_path: "hidden.txt" }, "no_pid"),
      tool("ping", { pid: selected }, "ping"),
      tool(
        "read",
        { pid: write, with_model: true, file_path: "hidden.txt" },
        "wrong",
      ),
      tool(
        "write",
        {
          pid: write,
          with_model: false,
          file_path: "private result.txt",
          content: 'a "quoted" line',
        },
        "write",
      ),
      tool(
        "write",
        {
          pid: write,
          with_model: false,
          file_path: "../outside.txt",
          content: "blocked",
        },
        "blocked",
      ),
    ];
  } else if (last.role === "user" && last.content.startsWith("native-pair ")) {
    const pid = Number(last.content.split(" ")[1]);
    message.tool_calls = ["a", "b", "c"].map((id, i) =>
      tool(
        "read",
        {
          pid,
          with_model: true,
          file_path: ["hello.txt", "rules.md", "from-command.txt"][i],
        },
        id,
      ),
    );
  } else if (last.role === "user" && last.content === "native-only") {
    message.tool_calls = [tool("process_list", {}, "only")];
  } else if (
    last.role === "user" &&
    last.content.startsWith("native-silent ")
  ) {
    message.tool_calls = [
      tool(
        "read",
        {
          pid: Number(last.content.split(" ")[1]),
          with_model: false,
          file_path: "hello.txt",
        },
        "silent",
      ),
    ];
  }
  if (message.tool_calls) message.content = null;
  if (input.messages.some((m) => m.content === "write-test")) {
    message.content = "process start tools.write";
  }
  res.writeHead(200, { "content-type": "application/json" });
  res.end(
    JSON.stringify({
      id: "test",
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
await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const service = new KernelService({ install, workspace });
const peer = new KernelService({ install, workspace });
let seq = 0;
const command = async (...argv) => {
  console.log("RUN", argv.slice(0, 5).join(" "));
  const result = await service.call("command.execute", {
    argv,
    request_id: "test_" + ++seq,
  });
  console.log("OK", JSON.stringify(result).slice(0, 160));
  return result;
};
try {
  await Promise.all([service.connect(), peer.connect()]);
  assert.equal(service.epoch, peer.epoch);
  await command("memory", "backend", "local", "--path", "memory-store");
  await command("create", "from-command.txt");
  await readFile(join(workspace, "from-command.txt"));
  const bare = (await command("process", "start", "context_scheduler"))
    .processes[0];
  await assert.rejects(
    command(
      "load",
      "tool",
      String(bare.pid),
      "with",
      "model",
      "chat/message/0-5",
      "--",
      "empty range",
    ),
    /model_not_configured/,
  );
  const withoutModel = await command(
    "load",
    "tool",
    String(bare.pid),
    "no",
    "model",
    "--",
    "no model",
  );
  assert.equal(withoutModel.at(-1).content, "no model");
  assert.equal(requests.length, 0);
  await command("process", "stop", String(bare.pid));
  await command("load", "env", "test.env");
  await service.call("secrets.set", {
    name: "EXTRA_KEY",
    value: "local-test-secret",
  });
  await command(
    "model",
    "use",
    "model.openai_chat_model",
    "--change",
    "base_url=http://127.0.0.1:" + server.address().port,
    "--change",
    "stream=false",
  );
  const plain = await command(
    "model",
    "run",
    "--",
    JSON.stringify({ messages: [{ role: "user", content: "独立模型" }] }),
  );
  assert.equal(plain.type, "model_turn");
  const generic = await command("process", "start", "tools.find");
  await command(
    "load",
    "tool",
    String(generic.processes[0].pid),
    "--",
    '{"path":"."}',
  );
  await assert.rejects(
    command(
      "load",
      "tool",
      String(generic.processes[0].pid),
      "forever",
      "--",
      "hello.txt",
    ),
  );
  await command("process", "stop", String(generic.processes[0].pid));
  const started = await command(
    "process",
    "start",
    "context_scheduler.linope_scheduler",
  );
  const pid = String(started.processes[0].pid);
  const target = started.processes[0];
  const processes = await peer.call("process.list");
  assert(processes.some((p) => p.capability === providerId && p.ready));
  assert.equal(new Set(processes.map((p) => p.pid)).size, processes.length);
  assert(processes.every((p, i) => !i || processes[i - 1].pid < p.pid));
  assert(!processes.some((p) => p.pid === generic.processes[0].pid));
  await writeFile(join(workspace, "rules.md"), "LOADED_PROMPT_FILE");
  const beforeQuery = (await peer.call("kernel.snapshot")).seq;
  const beforeRequests = requests.length;
  const history = async (id) =>
    (await peer.call("kernel.snapshot")).history[id]?.items ?? [];
  assert(
    !processes.some((p) => p.capability.startsWith("tools.")),
    "query prestarted tools",
  );
  await assert.rejects(
    peer.call("command.execute", {
      text: "process stop " + pid,
      expected_instance_id: "stale-instance",
    }),
  );
  const other = (await command("process", "start", "context_scheduler"))
    .processes[0];
  for (const entry of [target, other]) {
    const id = String(entry.pid);
    const load = (...tail) => command("load", "tool", id, ...tail);
    const before = await history(id);
    const timed = await load("for", "30m", "--", "rules.md");
    assert.equal(timed.loaded, true);
    const kept = await load("forever", "--", "rules.md");
    assert.equal(kept.loaded, true);
    const first = await load(
      "--",
      JSON.stringify({
        question: "process start tools.read",
        extra_prompt: "THIS_QUERY_ONLY",
      }),
    );
    assert(Array.isArray(first));
    assert.equal(first[0].role, "system");
    assert.match(first[0].content, /THIS_QUERY_ONLY/);
    assert.match(first[0].content, /LOADED_PROMPT_FILE/);
    assert.match(first[0].content, /tools\.read\t/);
    assert.doesNotMatch(first[0].content, /load tool \d+ -- /);
    assert.deepEqual(first.at(-1), {
      role: "user",
      content: "process start tools.read",
    });
    assert(
      !(await peer.call("process.list")).some((p) =>
        p.capability.startsWith("tools."),
      ),
    );
    const second = await load("--", "load tool 999 -- {}");
    assert.doesNotMatch(String(second[0]?.content ?? ""), /THIS_QUERY_ONLY/);
    assert.equal(second.at(-1).content, "load tool 999 -- {}");
    await assert.rejects(
      load("--", '{"operation":"advance"}'),
      /Unsupported context operation/,
    );
    const stored = await history(id);
    assert.deepEqual(
      stored.filter((row) => row.kind !== "system"),
      before.filter((row) => row.kind !== "system"),
      "raw context must not be committed as a model answer",
    );
  }
  const events = await service.call("kernel.events", { seq: beforeQuery });
  assert(
    events.events.some(
      (e) => e.kind === "command.completed" && e.pid === Number(pid),
    ),
  );
  const reader = (await command("process", "start", "tools.read")).processes[0];
  const query = () =>
    command(
      "load",
      "tool",
      pid,
      "--",
      JSON.stringify({
        question: "Read",
        disclosed: ["tools.read"],
        catalog: [{ id: "tools.read" }, { id: "tools.write" }],
      }),
    );
  const expanded = await query();
  const catalog = expanded[0].content.split("\n# Tools\n").at(-1);
  assert(!catalog.includes("load tool " + reader.pid + " -- "));
  assert(!catalog.includes("pid=" + reader.pid + " capability="));
  assert.doesNotMatch(catalog, /tools\.grep|full text/);
  await command("process", "stop", String(reader.pid));
  assert.doesNotMatch(
    (await query())[0].content,
    /load tool \d+ -- |pid=\d+ capability=/,
  );
  assert.equal(requests.length, beforeRequests, "query invoked the model");
  assert(
    !(await history(pid)).some((row) => String(row.content).includes("Read")),
  );
  await assert.rejects(
    command(
      "load",
      "tool",
      pid,
      "with",
      "model",
      "chat/message/0-5",
      "--",
      "empty range",
    ),
    /outside this process's address space/,
  );
  await writeFile(join(workspace, "hidden.txt"), "HIDDEN_RESULT");
  const direct = await command("model", "run", "--", "native-only");
  assert.equal(direct.blocks[0].type, "tool-call");
  assert.equal(requests.length, beforeRequests + 1);
  const run = (q) =>
    command("load", "tool", pid, "with", "model", "chat/message", "--", q);
  const final = await run("native-start");
  assert.equal(final.type, "model_turn");
  assert.match(JSON.stringify(final.tool_results), /HIDDEN_RESULT/);
  const local = await command("process", "show", pid, "message/0");
  const shared = await peer.call("process.show", {
    pid,
    selector: "chat/message/0",
  });
  assert.equal(local.items[0].content, "native-start");
  assert.equal(local.items[0].real, shared.items[0].real);
  assert.equal(local.items[0].address, "message/0");
  assert.equal(shared.items[0].address, "chat/message/0");
  await assert.rejects(peer.call("context.read", { selector: "message/0" }));
  assert.doesNotMatch(
    JSON.stringify(await peer.call("kernel.snapshot")),
    /HIDDEN_RESULT/,
  );
  const replayed = await peer.call("kernel.events", { seq: beforeQuery });
  for (const event of replayed.events ?? [])
    if (event.kind === "command.completed") {
      assert(!Object.hasOwn(event.data, "value"));
      assert.doesNotMatch(JSON.stringify(event.data), /HIDDEN_RESULT/);
    }
  assert.equal(requests.length, beforeRequests + 5);
  const firstInput = requests.at(-4);
  const targets = firstInput.tools.find(
    (t) => t.function.name === "process_start",
  ).function.parameters.properties.capability.enum;
  assert(targets.includes("tools.find"));
  for (const old of ["tools.glob", "tools.list_dir"]) {
    assert(!targets.includes(old));
    await assert.rejects(command("process", "start", old));
  }
  assert.match(
    firstInput.tools.find((t) => t.function.name === "process_list").function
      .description,
    /列出当前/,
  );
  assert.doesNotMatch(
    firstInput.messages[0].content,
    /### process list|# Tools/,
  );
  assert.match(firstInput.messages[0].content, /独立调用同轮提交/);
  assert.match(firstInput.messages[0].content, /pid=3.*with_model=true/);
  assert.match(
    firstInput.tools.find((t) => t.function.name === "process_start").function
      .description,
    /隔离持久状态/,
  );
  assert.equal(
    firstInput.tools.some((t) => t.function.name === "read"),
    false,
  );
  const next = requests.at(-1);
  const readTool = next.tools.find((t) => t.function.name === "read").function;
  assert(
    readTool.parameters.required.includes("pid") &&
      readTool.parameters.required.includes("file_path"),
  );
  assert.deepEqual(
    next.messages.slice(-4).map((m) => m.tool_call_id),
    ["read1", "read3", "read4", "read2"],
  );
  assert.match(next.messages.at(-4).content, /Linope proof/);
  assert.match(next.messages.at(-2).content, /LOADED_PROMPT_FILE/);
  assert.equal(next.messages.at(-1).tool_call_id, "read2");
  assert.equal(next.messages.at(-1).content, "结果未回传");
  assert.doesNotMatch(JSON.stringify(next), /HIDDEN_RESULT/);
  const newReader = (await peer.call("process.list")).find(
    (p) => p.capability === "tools.read",
  );
  const silent = await run("native-silent " + newReader.pid);
  assert.match(JSON.stringify(silent), /Linope proof/);
  assert.equal(requests.length, beforeRequests + 6);
  const saved = await history(pid);
  assert.equal(saved.filter((row) => row.content === "你好，Linope").length, 1);
  assert.doesNotMatch(
    JSON.stringify(saved),
    /HIDDEN_RESULT|native-silent|# Tools/,
  );
  const owned = (await query())[0].content.split("\n# Tools\n").at(-1);
  assert(owned.includes("load tool " + newReader.pid + " -- "));
  const runOther = (q) =>
    command(
      "load",
      "tool",
      String(other.pid),
      "with",
      "model",
      "chat/message",
      "--",
      q,
    );
  await runOther("native-start");
  const second = (await peer.call("process.list")).find(
    (p) => p.capability === "tools.read" && p.pid !== newReader.pid,
  );
  assert(second && second.ready);
  await runOther("native-foreign " + newReader.pid);
  const foreign = requests.at(-1).messages.slice(-3);
  const visible = JSON.parse(foreign[0].content);
  assert(!visible.some((p) => p.pid === newReader.pid));
  assert(visible.some((p) => p.pid === second.pid));
  assert(foreign.slice(1).every((m) => JSON.parse(m.content).error));
  await run("native-writer");
  const write = (await peer.call("process.list")).find(
    (p) => p.capability === "tools.write",
  );
  assert(write && write.ready);
  const pair = "native-pair " + newReader.pid;
  const beforePair = requests.length;
  const raw = await command("model", "run", "--", pair);
  assert.equal(raw.blocks.filter((b) => b.type === "tool-call").length, 3);
  assert.equal(requests.length, beforePair + 1);
  await run(pair);
  assert.equal(requests.length, beforePair + 3);
  assert.deepEqual(
    requests
      .at(-1)
      .messages.slice(-3)
      .map((m) => m.tool_call_id),
    ["a", "b", "c"],
  );
  assert.equal(
    (await peer.call("process.list")).filter(
      (p) => p.capability === "tools.read",
    ).length,
    2,
  );
  const mixed = await run("native-check " + newReader.pid + " " + write.pid);
  assert.equal(requests.length, beforePair + 5);
  const results = requests.at(-1).messages.slice(-6);
  assert.deepEqual(
    results.map((m) => m.tool_call_id),
    ["valid", "no_pid", "ping", "wrong", "write", "blocked"],
  );
  assert.match(results[0].content, /Linope proof/);
  assert.match(results[1].content, /Missing parameter: pid/);
  assert.equal(JSON.parse(results[2].content).pong, true);
  assert.match(results[3].content, /does not provide/);
  assert.deepEqual(
    results.slice(-2).map((m) => m.content),
    ["结果未回传", "结果未回传"],
  );
  assert.equal(mixed.tool_results.length, 2);
  assert.equal(
    await readFile(join(workspace, "private result.txt"), "utf8"),
    'a "quoted" line',
  );
  assert.doesNotMatch(
    JSON.stringify(await history(pid)),
    /HIDDEN_RESULT|private result.txt|outside.txt/,
  );
  await writeFile(
    join(workspace, "B.txt"),
    Array.from({ length: 10000 }, (_, i) => "B-original-" + (i + 1)).join("\n"),
  );
  const original = await command(
    "load",
    "tool",
    String(newReader.pid),
    "--",
    JSON.stringify({ file_path: "B.txt", limit: 10000 }),
  );
  await run("large-read " + newReader.pid);
  const batch = requests.at(-1).messages.slice(-3);
  assert.deepEqual(
    batch.map((m) => m.tool_call_id),
    ["parallel-0", "parallel-1", "parallel-2"],
  );
  assert.equal(batch[1].content, original);
  const largeReply = JSON.parse(batch[1].content);
  assert.equal(largeReply.returned, 10000);
  assert(largeReply.content.length > 200000);
  assert.match(largeReply.content, /B-original-10000$/);
  assert.doesNotMatch(JSON.stringify(requests.at(-1)), /HIDDEN_RESULT/);
  await writeFile(join(workspace, "B.txt"), "different");
  await command("process", "stop", String(second.pid));
  await command("process", "stop", String(write.pid));
  await command("process", "stop", String(newReader.pid));
  const beforeRecall = requests.length;
  await run("recall-line");
  assert.equal(
    requests.length,
    beforeRecall + 2,
    JSON.stringify(
      requests.at(-1).messages.map((m) => String(m.content).slice(0, 90)),
    ),
  );
  const recallCatalog = requests
    .at(-2)
    .messages.find(
      (m) =>
        typeof m.content === "string" &&
        m.content.startsWith('{"previous_tool_results":'),
    );
  const link = JSON.parse(recallCatalog.content).previous_tool_results.find(
    (e) => e.source === "B.txt",
  );
  assert.equal(link.tool, "process_show");
  assert.equal(link.pid, Number(pid));
  assert.match(link.selector, /^result\/[a-f0-9]+$/);
  assert.equal(link.lines, 10000);
  assert.equal(link.preview, largeReply.content.slice(0, 40000));
  const fromCommand = await command(
    "process",
    "show",
    pid,
    link.selector,
    "--version",
    String(link.version),
    "--start",
    "9000",
    "--end",
    "9000",
  );
  assert.match(fromCommand, /^ *9000\|B-original-9000$/);
  const show = requests.at(-2).tools.find((t) => t.function.name === link.tool);
  assert.deepEqual(show.function.parameters.required, ["pid", "selector"]);
  assert.match(show.function.description, /补读/);
  assert.doesNotMatch(
    JSON.stringify(requests.at(-2)),
    /B-original-9000|HIDDEN_RESULT/,
  );
  assert.equal(requests.at(-1).messages.at(-1).tool_call_id, "read-old-line");
  assert.equal(requests.at(-1).messages.at(-1).content, fromCommand);
  assert(
    !(await peer.call("process.list")).some(
      (p) => p.capability === "tools.read",
    ),
  );
  await runOther("recall-line");
  assert.equal(requests.length, beforeRecall + 3);
  assert(!JSON.stringify(requests.at(-1)).includes(link.selector));
  console.log("PASS process memory and authorized line recall after tool exit");
  // Ask the user explicitly, independently of the context queries.
  const ask = (await command("process", "start", "tools.ask_user"))
    .processes[0];
  const question = command(
    "load",
    "tool",
    String(ask.pid),
    "--",
    JSON.stringify({
      questions: [{ id: "q", question: "选择测试答案" }],
    }),
  );
  let pending;
  for (let n = 0; !pending; n++) {
    pending = (await peer.call("kernel.snapshot")).questions[0];
    assert(n < 200, "question was not published");
    if (!pending) await new Promise((resolve) => setTimeout(resolve, 20));
  }
  assert.equal(pending.prompt.questions[0].question, "选择测试答案");
  await peer.call("kernel.answer", {
    id: pending.id,
    value: { answers: ["完成"] },
  });
  assert.match(JSON.stringify(await question), /完成/);
  await command("process", "stop", String(ask.pid));
  const runCli = (argv) =>
    new Promise((resolve, reject) => {
      const child = spawn(
        process.execPath,
        [join(install, "tui/bin.js"), ...argv],
        {
          cwd: workspace,
          env: {
            ...process.env,
            LINOPE_ROOT: install,
            LINOPE_WORKSPACE: workspace,
          },
          windowsHide: true,
        },
      );
      let text = "";
      child.stdout.on("data", (d) => (text += d));
      child.stderr.on("data", (d) => (text += d));
      child.on("error", reject);
      child.on("exit", (code) =>
        code ? reject(new Error(text)) : resolve(text),
      );
    });
  const cli = JSON.parse(await runCli(["process", "list"]));
  assert(cli.some((p) => p.pid === Number(pid)));
  await new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [join(install, "tui/bin.js")], {
      cwd: workspace,
      env: {
        ...process.env,
        LINOPE_ROOT: install,
        LINOPE_WORKSPACE: workspace,
      },
      windowsHide: true,
    });
    let output = "",
      sent = false;
    const timer = setTimeout(() => {
      child.kill();
      reject(new Error("TUI startup timed out " + output.slice(-1200)));
    }, 15000);
    child.stdout.on("data", (d) => {
      output += d;
      if (!sent && /clerk\s+here/.test(output)) {
        sent = true;
        child.stdin.write("process list\n");
      }
      if (output.includes('"kind":"command.completed"')) {
        clearTimeout(timer);
        child.stdin.write("/quit\n");
      }
    });
    child.on("error", reject);
    child.on("exit", (code) => {
      clearTimeout(timer);
      code === 0 && sent
        ? resolve()
        : reject(new Error("TUI failed " + output.slice(-1200)));
    });
  });
  await assert.rejects(command("create", "../escaped.txt"), /workspace/);
  const read = readFile;
  async function verifyNoSecrets(dir) {
    for (const entry of await readdir(dir, { withFileTypes: true })) {
      const file = join(dir, entry.name);
      if (entry.isDirectory() && entry.name !== ".git")
        await verifyNoSecrets(file);
      else if (entry.isFile() && entry.name.endsWith(".json"))
        assert(
          !(await read(file, "utf8")).includes("local-test-secret"),
          "Credential leaked to " + file,
        );
    }
  }
  await verifyNoSecrets(join(workspace, ".linope/file_system"));
  const diagnostics = join(workspace, ".linope/file_system/diagnostics");
  try {
    for (const epoch of await readdir(diagnostics)) {
      for (const name of await readdir(join(diagnostics, epoch))) {
        const text = await read(join(diagnostics, epoch, name), "utf8");
        assert(
          !text.includes("local-test-secret"),
          "Credential leaked to diagnostic volume",
        );
      }
    }
  } catch (error) {
    if (error && error.code !== "ENOENT") throw error;
  }
  const caller = await peer.call("process.launch", {
    capability: "test.writer",
    resources: [
      {
        kind: "process",
        alias: "stopper",
        identity: { id: "*" },
        operations: ["stop"],
      },
      {
        kind: "process",
        alias: "writer",
        identity: { id: "tools.write" },
        operations: ["start"],
      },
      {
        kind: "tool",
        alias: "tools",
        identity: { id: "tools.write" },
        operations: ["call"],
        constraints: { tools: ["tools.write"], paths: ["reports/a.md"] },
      },
      {
        kind: "model",
        alias: "model",
        identity: { id: "workspace" },
        operations: ["call"],
      },
      {
        kind: "memory",
        alias: "notes",
        identity: { scope: "private" },
        operations: ["read"],
      },
    ],
  });
  const client = new KernelClient();
  await client.connect(service.port, service.epoch);
  await client.call("hello", {
    protocol: 2,
    role: "capability",
    credential: caller.credential,
  });
  const handles = async () =>
    Object.fromEntries(
      (await client.call("resource.list")).resources.map((row) => [
        row.alias,
        row,
      ]),
    );
  client.onRequest(async (msg) => {
    if (msg.method === "resource.refresh" || msg.method === "kernel.cancel")
      return;
    const ctx = bindDependencies(client, {
      pid: caller.pid,
      instanceId: caller.instance_id,
      generation: caller.generation,
      workspace,
      kernelEpoch: service.epoch,
      taskId: msg.params.task_id,
      requestId: msg.params.call_id,
      handles: await handles(),
    });
    const turn = await ctx.model.run({
      messages: [{ role: "user", content: "write-test" }],
    });
    assert.equal(turn.type, "model_turn");
    assert(
      !(await client.call("process.list")).some(
        (p) => p.capability === "tools.write",
      ),
    );
    const started = await client.call("command.execute", {
      argv: ["process", "start", "tools.write"],
      request_id: "start-writer",
      parent_request_id: msg.params.call_id,
      expected_epoch: service.epoch,
    });
    const pid = started.processes[0].pid;
    await assert.rejects(ctx.tools.call(undefined, "write", {}), /PID/);
    return (
      await ctx.tools.call(pid, "write", {
        file_path: "reports/a.md",
        content: "报告正文",
      })
    ).result;
  });
  client.listen().catch(() => {});
  try {
    await mkdir(join(workspace, "reports"));
    const victim = (await command("process", "start", "tools.ask_user"))
      .processes[0];
    const unbound = (await handles()).stopper;
    await assert.rejects(
      client.call("process.stop", { instance_id: victim.instance_id }),
    );
    await client.call("resource.request", {
      handle: unbound.handle,
      operation: "stop",
      instance_id: victim.instance_id,
    });
    const old = await handles();
    assert.notEqual(old.stopper.handle, unbound.handle);
    await assert.rejects(
      client.call("process.stop", { instance_id: target.instance_id }),
    );
    await client.call("process.stop", { instance_id: victim.instance_id });
    const independent = await peer.call("process.launch", {
      capability: "test.independent",
      authority: "admin",
      resources: [
        {
          kind: "process",
          alias: "own",
          identity: { id: "tools.read" },
          operations: ["start"],
        },
      ],
    });
    const independentClient = new KernelClient();
    await independentClient.connect(service.port, service.epoch);
    await independentClient.call("hello", {
      protocol: 2,
      role: "capability",
      credential: independent.credential,
    });
    await command("load", "tool", String(caller.pid), "--", "{}");
    assert.equal(
      await readFile(join(workspace, "reports/a.md"), "utf8"),
      "报告正文",
    );
    const writer = (await peer.call("process.list")).find(
      (p) => p.capability === "tools.write",
    );
    const submit = (path, id) =>
      client.call("command.execute", {
        request_id: id,
        expected_epoch: service.epoch,
        expected_instance_id: writer.instance_id,
        text:
          "load tool " +
          writer.pid +
          " -- " +
          JSON.stringify({ file_path: path, content: "again" }),
      });
    await assert.rejects(submit("reports/b.md", "denied"));
    await assert.rejects(readFile(join(workspace, "reports/b.md")), /ENOENT/);
    await assert.rejects(
      submit("reports/a.md", "denied"),
      /different parameters/,
    );
    const { version } = await peer.call("policy.show");
    await assert.rejects(
      client.call("policy.changed", { base_version: version }),
    );
    await assert.rejects(
      peer.call("policy.install", { base_version: version, mode: "bogus" }),
    );
    assert.equal((await peer.call("policy.show")).version, version);
    await peer.call("policy.install", {
      base_version: version,
      mode: "read-only",
    });
    await assert.rejects(
      peer.call("policy.install", {
        base_version: version,
        mode: "workspace-write",
      }),
    );
    await assert.rejects(
      client.call("resource.operate", {
        handle: old.writer.handle,
        operation: "start",
        arguments: {},
      }),
    );
    for (let n = 0; ; n++) {
      const fresh = await handles();
      if (fresh.writer && fresh.writer.handle !== old.writer.handle) {
        assert.equal(fresh.notes.handle, old.notes.handle);
        break;
      }
      assert(n < 150, "No refreshed grants");
      await new Promise((resolve) => setTimeout(resolve, 40));
    }
    const denied = await submit("reports/a.md", "read_only").then(
      (result) => JSON.parse(result).success === false,
      (err) =>
        /authorized|authorization|permission|read.only/i.test(err.message),
    );
    assert(denied, "A read-only writer accepted a write");
    const previous = await handles();
    const active = (await peer.call("process.list")).find(
      (p) => p.capability === providerId,
    );
    await command("process", "stop", String(active.pid));
    assert.equal((await peer.call("policy.show")).sandbox_available, false);
    assert.equal((await handles()).writer, undefined);
    assert.equal(
      (await independentClient.call("resource.list")).resources[0].handle,
      independent.view.resources[0].handle,
    );
    independentClient.close();
    assert.equal((await handles()).notes.handle, old.notes.handle);
    for (let n = 0; ; n++) {
      const current = await handles();
      if (current.writer) {
        assert.notEqual(current.writer.handle, previous.writer.handle);
        assert.equal(current.notes.handle, old.notes.handle);
        assert((await peer.call("policy.show")).version > version + 1);
        break;
      }
      assert(n < 300, "Provider failed to restore reviewed permissions");
      await new Promise((resolve) => setTimeout(resolve, 75));
    }
    assert.equal(
      await readFile(join(workspace, "reports/a.md"), "utf8"),
      "报告正文",
    );
  } finally {
    client.close();
  }
  const before = await peer.call("process.list");
  service.close();
  assert.equal((await peer.call("process.list")).length, before.length);
  console.log(
    "PASS shared kernel, commands, context queries, independent model and tool calls",
    workspace,
  );
} finally {
  try {
    await peer.call("kernel.stop");
  } catch {}
  service.close();
  peer.close();
  await new Promise((resolve) => server.close(resolve));
}
