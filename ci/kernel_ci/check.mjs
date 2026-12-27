import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
const manifest = fileURLToPath(
  new URL("../../kernel/Cargo.toml", import.meta.url),
);
for (const args of [
  ["fmt", "--manifest-path", manifest, "--check"],
  [
    "clippy",
    "--manifest-path",
    manifest,
    "--locked",
    "--all-targets",
    "--",
    "-D",
    "warnings",
  ],
  ["test", "--manifest-path", manifest, "--locked"],
]) {
  const result = spawnSync("cargo", args, {
    stdio: "inherit",
    windowsHide: true,
  });
  if (result.status !== 0) process.exit(result.status ?? 1);
}
