import assert from "node:assert/strict";
import { spawn, execFile } from "node:child_process";
import { promisify } from "node:util";
import { createHash } from "node:crypto";
import { mkdir, mkdtemp, readFile, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { KernelService, kernelBinary } from "./kernel-service.mjs";
const install = dirname(dirname(fileURLToPath(import.meta.url)));
const workspace = await mkdtemp(join(tmpdir(), "linope-electron-"));
// The two explicitly started find instances need workspace file grants.
const id = "sandbox.policy";
const sha256 = createHash("sha256")
  .update(await readFile(join(install, "plugins", id + ".lp")))
  .digest("hex");
await mkdir(join(workspace, ".linope"));
await writeFile(
  join(workspace, ".linope", "sandbox.json"),
  JSON.stringify({ provider: { id, sha256 }, mode: "read-only" }),
);
const service = new KernelService({ install, workspace });
try {
  const env = {
    ...process.env,
    LINOPE_ROOT: install,
    LINOPE_WORKSPACE: workspace,
    LINOPE_SMOKE_RESULT: join(workspace, "result.json"),
  };
  delete env.ELECTRON_RUN_AS_NODE;
  const cli = async (program, args) => {
    const { stdout } = await promisify(execFile)(program, args, {
      cwd: workspace,
      env,
      windowsHide: true,
      timeout: 40000,
    });
    return JSON.parse(stdout);
  };
  const native = (...args) => cli(kernelBinary(install), args);
  const terminal = (...args) =>
    cli(process.execPath, [join(install, "tui/bin.js"), ...args]);
  const desktop = new Promise((resolve, reject) => {
    const child = spawn(
      process.execPath,
      [
        join(install, "ui/node_modules/electron/cli.js"),
        join(install, "ui/electron/tests/connection-smoke.cjs"),
      ],
      { cwd: workspace, env, windowsHide: true, stdio: "inherit" },
    );
    const timer = setTimeout(() => {
      child.kill();
      reject(new Error("Electron launcher timed out"));
    }, 30000);
    child.on("error", reject);
    child.on("exit", (code) => {
      clearTimeout(timer);
      code === 0 ? resolve() : reject(new Error("Electron exited " + code));
    });
  });
  const [snapshot, fromNative, fromTerminal] = await Promise.all([
    service.connect(),
    native("process", "list"),
    terminal("process", "list"),
    desktop,
  ]);
  const result = JSON.parse(
    await readFile(join(workspace, "result.json"), "utf8"),
  );
  assert.equal(result.epoch, snapshot.epoch);
  assert.deepEqual(result.processes, fromNative);
  assert.deepEqual(result.processes, fromTerminal);
  assert.equal((await native("status")).epoch, snapshot.epoch);
  const [a, b] = await Promise.all([
    native("process", "start", "tools.find"),
    terminal("process", "start", "tools.find"),
  ]);
  assert.notEqual(a.processes[0].pid, b.processes[0].pid);
  const list = await service.call("command.execute", { text: "process list" });
  assert.deepEqual(
    list.map((p) => p.pid),
    [1, 2, 3],
  );
  assert.deepEqual(list, await native("process", "list"));
  assert.deepEqual(list, await terminal("process", "list"));
  assert.equal((await service.call("kernel.ping")).epoch, snapshot.epoch);
  console.log(
    "PASS desktop reconnects to the shared kernel and closing the window keeps it alive",
  );
} finally {
  try {
    await service.call("kernel.stop");
  } catch {}
  service.close();
}
