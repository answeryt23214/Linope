import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { join, dirname } from "node:path";
const root = fileURLToPath(new URL("../", import.meta.url)),
  node = process.execPath,
  npm = join(dirname(node), "node_modules/npm/bin/npm-cli.js");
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
  ["cargo", ["test", "--manifest-path", "kernel/Cargo.toml", "--locked"]],
  [node, [npm, "test", "--prefix", "capability"]],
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
];
for (const [command, args] of commands) {
  const result = spawnSync(command, args, {
    cwd: root,
    stdio: "inherit",
    windowsHide: true,
  });
  if (result.status !== 0) process.exit(result.status ?? 1);
}
