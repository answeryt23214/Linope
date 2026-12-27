import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
const root = fileURLToPath(new URL("../", import.meta.url));
const node = process.execPath;
const npm = join(dirname(node), "node_modules/npm/bin/npm-cli.js");
const commands = [
  [node, ["scripts/check-offline.mjs"]],
  ["cargo", ["fmt", "--manifest-path", "kernel/Cargo.toml", "--check"]],
  [
    "cargo",
    [
      "clippy",
      "--manifest-path",
      "kernel/Cargo.toml",
      "--locked",
      "--all-targets",
      "--",
      "-D",
      "warnings",
    ],
  ],
  [
    "cargo",
    ["test", "--release", "--manifest-path", "kernel/Cargo.toml", "--locked"],
  ],
  [node, [npm, "test", "--prefix", "capability"]],
  [node, ["scripts/check-connection.mjs"]],
  [node, ["scripts/check-scheduler.mjs"]],
  [node, ["scripts/check-scheduler-concurrency.mjs"]],
  ...["editor", "focus", "screen", "select"].map((name) => [
    node,
    ["--import", "tsx", "tui/" + name + ".check.ts"],
  ]),
  [node, ["--import", "tsx", "ui/src/desktop/link/task-route.check.ts"]],
  [
    node,
    [
      "ui/node_modules/typescript/bin/tsc",
      "-p",
      "ui/tsconfig.json",
      "--noEmit",
    ],
  ],
  [node, [npm, "run", "build", "--prefix", "ui"]],
  [node, ["--test", "ui/electron/tests/plugin-windows.test.cjs"]],
  [node, ["scripts/check-desktop.mjs"]],
];
for (const [command, args] of commands) {
  const result = spawnSync(command, args, {
    cwd: root,
    stdio: "inherit",
    windowsHide: true,
  });
  if (result.status !== 0) {
    if (result.error) console.error(result.error);
    process.exit(result.status ?? 1);
  }
}
