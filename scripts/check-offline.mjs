import { readLpFile, pluginFileName } from "../capability/scripts/lp.mjs";
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { readdir, readFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
const root = fileURLToPath(new URL("../", import.meta.url)),
  skip = new Set([
    "node_modules",
    "target",
    "dist",
    "build",
    ".git",
    ".migration-work",
  ]);
const removed = [
  "capability/processes.json",
  "capability/metadata.json",
  "capability/model/catalog.json",
  "capability/model/model_provider/anthropic_model/anthropic_model.json",
  "capability/model/model_provider/gemini_model/gemini_model.json",
  "capability/model/model_provider/openai_chat_model/openai_chat_model.json",
  "capability/model/model_provider/openai_response_model/openai_response_model.json",
  "capability/context_scheduler/linope.json",
  "capability/sandbox/profiles.json",
  "capability/sandbox/sandbox/src/sandbox.sandbox.lp",
  "capability/tools/external_tools/mcp/hub.json",
  "kernel/command/online.rs",
  "kernel/command/process/clerk.rs",
  "kernel/command/process/talk.rs",
  "kernel/command/process/process.rs",
  "capability/program.py",
  "capability/process_adapter.py",
  "capability/programs.json",
  "capability/context_scheduler/door.py",
  "capability/session/terminal.py",
  "capability/context_scheduler/pi/main.mjs",
  "kernel/process/process_runtime/runtime.rs",
  "kernel/process/process_runtime/adapter.rs",
  "tui/link/session.ts",
  "tui/link/protocol.ts",
  "ui/electron/kernel-session.cjs",
  "ui/src/desktop/link/useKernelSession.ts",
];
for (const name of removed)
  assert(!existsSync(join(root, name)), `Old connection remains: ${name}`);
for (const name of removed.filter(
  (name) =>
    name.startsWith("capability/") &&
    name !== "capability/program.py" &&
    name !== "capability/process_adapter.py",
)) {
  const compiled = name
    .replace("capability/", "capability/dist/")
    .replace(/\.py$/, ".js");
  assert(
    !existsSync(join(root, compiled)),
    `Old connection build remains: ${compiled}`,
  );
}
async function* sources(folder) {
  for (const e of await readdir(folder, { withFileTypes: true })) {
    if (skip.has(e.name)) continue;
    const p = join(folder, e.name);
    if (e.isDirectory()) yield* sources(p);
    else yield p;
  }
}
for (const group of ["kernel", "capability", "tui", "ui/electron"])
  for await (const file of sources(join(root, group))) {
    assert(!/\.(py|pyc|pyo)$/.test(file), `Owned Python remains: ${file}`);
    if (
      !/\.(rs|ts|mjs|cjs)$/.test(file) ||
      file.includes(`${join("", "tests")}`)
    )
      continue;
    const code = await readFile(file, "utf8");
    if (group === "kernel" && file.endsWith(".rs")) {
      assert(
        !code.includes("linope_scheduler"),
        "Kernel imports a concrete context scheduler",
      );
      assert(
        !/\bOnlineKernel\b|mod online;/.test(code),
        "Duplicate kernel runtime in " + file,
      );
      if (file !== join(root, "kernel/runtime/host/server.rs"))
        assert(
          !/KernelRuntime::open\(/.test(code),
          "Runtime opened outside the workspace server: " + file,
        );
      if (
        [
          "process",
          "resource",
          "communication",
          "file_system",
          "scheduler",
          "thread",
        ].some((name) => file.startsWith(join(root, "kernel", name)))
      )
        assert(
          !code.includes("runtime::KernelRuntime"),
          "Lower module depends on the command runtime: " + file,
        );
    }
    for (const token of [
      "LINOPE_PYTHON",
      "LINOPE_SANDBOX_GATE",
      "LINOPE_MODEL_DRIVER",
      "PYTHONPATH",
      "capability.program",
      "process_adapter.py",
    ])
      assert(!code.includes(token), `Old runtime dependency ${token}: ${file}`);
  }
for (const name of [
  "capability/context_scheduler/linope_scheduler.ts",
  "capability/file_system/client.ts",
  "kernel/runtime/kernel.rs",
  "scripts/kernel-service.mjs",
]) {
  assert(existsSync(join(root, name)), "Missing live component: " + name);
}
const launcher = await readFile(
  join(root, "kernel/process/process_manager/launcher.rs"),
  "utf8",
);
assert(!launcher.includes("NODE_PATH"), "Launcher still forwards NODE_PATH");
const lpRuntime = await readFile(join(root, "kernel/runtime/lp.rs"), "utf8");
for (const token of [
  "link_node_modules",
  "is_relative_entry",
  'Some("node")',
  'min != "24"',
])
  assert(
    !lpRuntime.includes(token),
    `LP runtime still has Node-specific logic: ${token}`,
  );
const lpLoader = await readFile(join(root, "capability/lp.ts"), "utf8");
assert(
  !lpLoader.includes(".lp.json"),
  "Capability loader still searches .lp.json",
);
let lpJson = 0;
const lpOriginals = new Set();
const packages = new Set();
for await (const file of sources(join(root, "capability"))) {
  if (file.endsWith(".lp.json")) lpJson += 1;
  if (file.endsWith(".lp")) {
    const { descriptor } = await readLpFile(file);
    assert(
      descriptor.id && !lpOriginals.has(descriptor.id),
      "Invalid or duplicate LP in " + file,
    );
    lpOriginals.add(descriptor.id);
    if (!descriptor.library && descriptor.process !== false)
      packages.add(pluginFileName(descriptor.id));
  }
}
assert.equal(lpJson, 0, "Handwritten .lp.json declarations remain");
assert(packages.size > 0 && !lpOriginals.has("sandbox.sandbox"));
assert.deepEqual(
  new Set(
    (await readdir(join(root, "plugins"))).filter((name) =>
      name.endsWith(".lp"),
    ),
  ),
  packages,
);
for (const name of [
  "capability/processes.json",
  "capability/metadata.json",
  "capability/programs.json",
])
  assert(!existsSync(join(root, name)), `Global registry remains: ${name}`);
const native = await readFile(join(root, "kernel/main.rs"), "utf8");
assert(native.includes("host::execute("));
assert(!native.includes("dispatch::") && !native.includes("KernelRuntime"));
const server = await readFile(
  join(root, "kernel/runtime/host/client.rs"),
  "utf8",
);
assert.equal(server.match(/client\.call\("command\.execute"/g)?.length, 1);
const actions = await readFile(
  join(root, "kernel/runtime/rpc/actions.rs"),
  "utf8",
);
const dispatchStart = actions.indexOf("fn dispatch(");
const dispatchOpen = actions.indexOf("{", dispatchStart);
let depth = 0;
let dispatchEnd = dispatchOpen;
for (let index = dispatchOpen; index < actions.length; index += 1) {
  if (actions[index] === "{") depth += 1;
  else if (actions[index] === "}") {
    depth -= 1;
    if (depth === 0) {
      dispatchEnd = index;
      break;
    }
  }
}
const dispatch = actions.slice(dispatchStart, dispatchEnd + 1);
for (const method of [
  "secrets.set",
  "session.close",
  "command.execute",
  "process.init",
  "process.ready",
  "process.progress",
  "kernel.ping",
  "kernel.snapshot",
  "kernel.events",
  "kernel.ask",
  "kernel.pollAnswer",
  "kernel.answer",
  "kernel.cancel",
  "kernel.stop",
  "policy.install",
  "policy.show",
  "policy.changed",
  "resource.request",
  "process.resolve",
  "process.list",
  "process.show",
  "process.launch",
  "process.stop",
  "resource.list",
  "resource.operate",
  "context.search",
  "context.read",
  "capability.list",
  "terminal.open",
  "terminal.read",
  "terminal.send",
  "terminal.close",
])
  assert(
    dispatch.includes(`"${method}"`),
    `Missing dispatch method: ${method}`,
  );
assert(
  !dispatch.includes('"broker.call"'),
  "Raw broker access bypasses authorized routing",
);
for (const [token, reason] of [
  ["GitStore", "actions.rs operates Git"],
  ["commit_sealed", "actions.rs operates Git"],
  ["git_store", "actions.rs operates Git"],
  ["Command::new", "actions.rs starts a host process"],
  ["launcher::", "actions.rs starts a host process"],
  ["FileDoor", "actions.rs reads or writes a business file"],
  ["read_managed", "actions.rs reads or writes a business file"],
  ["write_managed", "actions.rs reads or writes a business file"],
  ["compile_stamped", "actions.rs compiles a resource declaration"],
  ["compile_granted", "actions.rs compiles a resource declaration"],
  ["from_params", "actions.rs compiles a resource declaration"],
  ["memory_contents", "actions.rs operates memory storage"],
  ["memory_operation", "actions.rs operates memory storage"],
  ["remember(", "actions.rs operates memory storage"],
])
  assert(!actions.includes(token), `${reason}: ${token}`);
assert(actions.includes("fn dispatch("));
assert(actions.includes("fn is_admin_method("));
assert.equal((actions.match(/struct KernelRuntime/g) || []).length, 0);
const preload = await readFile(join(root, "ui/electron/preload.cjs"), "utf8");
assert(preload.includes("kernel:connect"));
assert(!preload.includes("nodeIntegration"));
const desktop = await readFile(
  join(root, "ui/src/desktop/link/useDesktopState.ts"),
  "utf8",
);
assert(desktop.includes("connect()"));
assert(!desktop.includes("startTerminalSession"));
console.log("Connection and scheduler boundaries verified.");
