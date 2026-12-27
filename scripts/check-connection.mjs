import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import {
  existsSync,
  mkdtempSync,
  readFileSync,
  readdirSync,
  rmSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { KernelService } from "./kernel-service.mjs";

import { KernelClient } from "../capability/dist/file_system/client.js";
const root = fileURLToPath(new URL("../", import.meta.url));
const built = spawnSync(
  "cargo",
  [
    "build",
    "--release",
    "--manifest-path",
    "kernel/Cargo.toml",
    "--offline",
    "--message-format=json",
  ],
  { cwd: root, encoding: "utf8" },
);
if (built.status !== 0) {
  process.stderr.write(built.stderr || "");
  process.exit(built.status ?? 1);
}
let binary = "";
for (const line of built.stdout.split(/\r?\n/)) {
  if (!line.trim()) continue;
  const message = JSON.parse(line);
  if (message.executable && message.target?.name === "linope-kernel")
    binary = message.executable;
}
if (!binary) throw new Error("cargo did not report the kernel executable");
const workspace = mkdtempSync(join(tmpdir(), "linope-connection-"));
const proof = join(workspace, "peer-proof.txt");
const kernel = spawn(
  binary,
  ["serve", "--workspace", workspace, "--install", root],
  {
    cwd: workspace,
    env: { ...process.env, LINOPE_PEER_PROOF: proof },
    stdio: ["ignore", "pipe", "pipe"],
    windowsHide: true,
  },
);
try {
  const service = new KernelService({ install: root, workspace });
  for (let attempt = 0; attempt < 50; attempt++) {
    try {
      await service.connect({ start: false });
      break;
    } catch (err) {
      if (attempt === 49) throw err;
    }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  const info = service;
  const admin = service.client;
  const control = join(workspace, ".linope");
  const unauthorized = new KernelClient();
  await unauthorized.connect(info.port, "");
  await assert.rejects(unauthorized.authenticate("0".repeat(64)), /proof/);
  unauthorized.close();
  for (const name of ["kernel.json", "admin.token"])
    assert(!readdirSync(control).includes(name));
  // One delayed event poll must not tear down in-flight command promises.
  const watcher = new KernelService({ install: root, workspace });
  watcher.epoch = info.epoch;
  watcher.seq = 10;
  let polls = 0;
  watcher.client = {
    async call(method, params) {
      assert.equal(method, "kernel.events");
      assert.equal(params.seq, 10);
      if (++polls === 1) throw new Error("kernel.events timed out");
      return {
        events: [{ seq: 11, kind: "process.progress", request_id: "B" }],
      };
    },
    close() {
      assert.fail("event polling closed the command channel");
    },
  };
  watcher.subscribe((event) => {
    assert.equal(event.turn_id, "B");
    watcher.stopped = true;
  });
  await watcher.watch();
  assert.equal(polls, 2);
  assert.equal(watcher.seq, 11);
  const pong = await admin.call("kernel.ping", {});
  if (!pong.pong) throw new Error("kernel ping failed");
  const native = (...args) =>
    spawnSync(binary, args, {
      cwd: workspace,
      encoding: "utf8",
      windowsHide: true,
      timeout: 15000,
      env: { ...process.env, LINOPE_ROOT: root, LINOPE_WORKSPACE: workspace },
    });
  const status = native("status");
  assert.equal(status.status, 0, status.stderr);
  assert.equal(JSON.parse(status.stdout).epoch, info.epoch);
  const explicit = spawnSync(
    process.execPath,
    [join(root, "tui/bin.js"), "kernel", "status", "--workspace", workspace],
    {
      cwd: root,
      encoding: "utf8",
      windowsHide: true,
      timeout: 15000,
      env: { ...process.env, LINOPE_ROOT: root, LINOPE_WORKSPACE: root },
    },
  );
  assert.equal(explicit.status, 0, explicit.stderr);
  assert.equal(JSON.parse(explicit.stdout).epoch, info.epoch);
  await assert.rejects(
    admin.call("process.launch", { capability: "test.unprivileged", pid: 42 }),
    /PID/,
  );
  const sandbox = await admin.call("process.launch", {
    capability: "test.unprivileged",
  });
  const sandboxClient = new KernelClient();
  await sandboxClient.connect(info.port, info.epoch);
  await sandboxClient.call("hello", {
    role: "capability",
    credential: sandbox.credential,
    protocol: 2,
  });
  const repeated = new KernelClient();
  await repeated.connect(info.port, info.epoch);
  await assert.rejects(
    repeated.call("hello", {
      role: "capability",
      credential: sandbox.credential,
      protocol: 2,
    }),
    /credential/,
  );
  repeated.close();
  assert(sandbox.pid > 0);
  await sandboxClient.call("kernel.ping", {});
  await assert.rejects(
    sandboxClient.call("command.execute", { text: "process list" }),
  );
  const rows = await service.call("command.execute", {
    text: "process list",
    request_id: "list-once",
  });
  assert.deepEqual(JSON.parse(native("process", "list").stdout), rows);
  await assert.rejects(
    admin.call("command.execute", {
      text: "create repeated.txt",
      request_id: "list-once",
    }),
    /Duplicate/,
  );
  assert(!readdirSync(workspace).includes("repeated.txt"));
  const duplicate = native(
    "serve",
    "--workspace",
    workspace,
    "--install",
    root,
  );
  assert.equal(duplicate.status, 2, duplicate.stderr);
  assert.equal(JSON.parse(native("status").stdout).epoch, info.epoch);
  const shown = await admin.call("policy.show", {});
  assert.equal(shown.provider, null);
  await assert.rejects(
    sandboxClient.call("policy.changed", { base_version: 0 }),
  );
  await assert.rejects(
    admin.call("process.launch", {
      capability: "test.unprivileged",
      resources: [
        {
          kind: "file",
          alias: "workspace",
          identity: { root: workspace },
          operations: ["write"],
        },
      ],
    }),
  );
  const peer = join(
    workspace,
    process.platform === "win32" ? "peer.exe" : "peer",
  );
  const compiled = spawnSync(
    "rustc",
    [join(root, "ci", "connection", "peer.rs"), "-o", peer],
    { stdio: "inherit" },
  );
  if (compiled.status !== 0) process.exit(compiled.status ?? 1);
  await admin.call("process.launch", {
    capability: "peer",
    command: [peer, "中文 参数", 'quote"here', proof],
    resources: [
      {
        kind: "memory",
        alias: "notes",
        identity: { scope: "chat" },
        operations: ["read"],
      },
    ],
  });
  const text = await waitForText(proof);
  if (!text.includes("中文 参数") || !text.includes('quote"here')) {
    throw new Error(`peer argv was not preserved: ${text}`);
  }
  assert(!readdirSync(join(control, "file_system")).includes("sessions"));
  if (existsSync(join(control, "file_system", "runtime")))
    assert(
      !readdirSync(join(control, "file_system", "runtime"), {
        recursive: true,
      }).some((name) =>
        /ingress|to_kernel|from_kernel|model-calls|model-results|boot/.test(
          name,
        ),
      ),
    );
  sandboxClient.close();
  service.close();
  console.log("Connection check passed.");
} finally {
  if (!kernel.killed) kernel.kill();
  await new Promise((resolve) => {
    if (kernel.exitCode !== null || kernel.signalCode !== null) resolve();
    else kernel.once("exit", resolve);
  });
  for (let attempt = 0; attempt < 10; attempt += 1) {
    try {
      rmSync(workspace, { recursive: true, force: true });
      break;
    } catch {
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
  }
}

async function waitForText(file) {
  for (let attempt = 0; attempt < 50; attempt += 1) {
    try {
      return readFileSync(file, "utf8");
    } catch {
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
  }
  throw new Error("peer did not record its arguments");
}
