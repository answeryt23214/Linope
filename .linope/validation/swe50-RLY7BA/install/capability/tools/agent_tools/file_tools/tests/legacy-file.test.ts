import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, writeFile, rm } from "node:fs/promises";
import path from "node:path";
import os from "node:os";
import { FileTools } from "../file_plugin.js";
import {
  SandboxFileAccess,
  resolve_policy,
} from "../../../../sandbox/access.js";
test("consolidated file tools preserve read budgets, dedup, stale warnings and unavailable patch mode", async () => {
  const folder = await mkdtemp(path.join(os.tmpdir(), "linope-file-ops-"));
  try {
    const context = {
        cwd: folder,
        files: new SandboxFileAccess(
          await resolve_policy({ cwd: folder, scope: "workspace" }),
        ),
      },
      files = new FileTools(context, { file_read_max_chars: 30 });
    await files.write_file_tool({
      path: "a.txt",
      content: "first\nsecond\nthird\n",
    });
    const read = await files.read_file_tool({ path: "a.txt" });
    assert.match(String(read.content), /^1\|first/);
    assert.equal(
      (await files.read_file_tool({ path: "a.txt" })).unchanged,
      true,
    );
    assert.match(
      String((await files.read_file_tool({ path: "a.txt" })).error),
      /BLOCKED/,
    );
    await new Promise((resolve) => setTimeout(resolve, 20));
    await writeFile(path.join(folder, "a.txt"), "external");
    const result = await files.write_file_tool({
      path: "a.txt",
      content: "new",
    });
    assert.match(String(result._warning), /modified/);
    const updated = await files.read_file_tool({ path: "a.txt" });
    assert.match(String(updated.content), /new/);
    assert.match(
      String((await files.patch_tool({ mode: "patch", patch: "..." })).error),
      /unavailable/,
    );
  } finally {
    await rm(folder, { recursive: true, force: true });
  }
});
