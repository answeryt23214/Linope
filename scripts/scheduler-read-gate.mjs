// Preloaded only by tools.read in the test installation. Hold the *real*
// workspace read result while leaving the capability's RPC reader running.
import { existsSync } from "node:fs";
import { mkdir } from "node:fs/promises";
import { dirname, join } from "node:path";
import { pathToFileURL } from "node:url";
import { setTimeout as delay } from "node:timers/promises";

const local = join(dirname(process.argv[1] ?? ""), "sandbox/access.js");
const { SandboxFileAccess } = await import(
  existsSync(local)
    ? pathToFileURL(local).href
    : "../capability/dist/sandbox/access.js"
);
const read = SandboxFileAccess.prototype.read;
SandboxFileAccess.prototype.read = async function (path, ...rest) {
  const value = await read.call(this, path, ...rest);
  if (/^hold-[a-z]+\.txt$/.test(path)) {
    await mkdir(`${path}.entered.${process.pid}`);
    const deadline = performance.now() + 300_000;
    while (!existsSync(`${path}.release`)) {
      if (performance.now() >= deadline)
        throw new Error(`Gate expired: ${path}`);
      await delay(20);
    }
  }
  return value;
};
