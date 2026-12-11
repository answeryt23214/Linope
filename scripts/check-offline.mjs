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
  "capability/program.py",
  "capability/process_adapter.py",
  "capability/programs.json",
  "capability/context_scheduler/door.py",
  "capability/session/terminal.py",
  "capability/context_scheduler/pi/main.mjs",
  "kernel/command/actions.rs",
  "kernel/command/server.rs",
  "kernel/scheduler/model_core/provider.rs",
  "kernel/process/process_runtime/runtime.rs",
  "kernel/process/process_runtime/adapter.rs",
  "tui/link/session.ts",
  "tui/link/protocol.ts",
  "ui/electron/kernel-session.cjs",
  "ui/src/desktop/link/useKernelSession.ts",
];
for (const name of removed)
  assert(!existsSync(join(root, name)), `Old connection remains: ${name}`);
for (const name of removed.filter((name) => name.startsWith("capability/"))) {
  const compiled = name.replace("capability/", "capability/dist/").replace(/\.py$/, ".js");
  assert(!existsSync(join(root, compiled)), `Old connection build remains: ${compiled}`);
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
const map = JSON.parse(
  await readFile(join(root, "docs/capability-ts-migration-map.json"), "utf8"),
);
assert.equal(map.files.length, 163);
for (const item of map.files) {
  assert(
    !existsSync(join(root, item.source)),
    `Old source remains: ${item.source}`,
  );
  assert.notEqual(item.status, "pending");
  if (item.target)
    assert(
      existsSync(resolve(root, item.target)),
      `Missing replacement: ${item.target}`,
    );
}
const preload = await readFile(join(root, "ui/electron/preload.cjs"), "utf8");
assert(!/kernel:|session:|prompt:/.test(preload));
const desktop = await readFile(
  join(root, "ui/src/desktop/link/useDesktopState.ts"),
  "utf8",
);
assert(desktop.includes("canSend: false"));
assert(!/ipcRenderer|startTerminalSession/.test(desktop));
console.log(
  `Offline boundary verified; ${map.files.length} source dispositions checked.`,
);
