import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, readFile, rm, mkdir } from "node:fs/promises";
import path from "node:path";
import os from "node:os";
import { createCommands } from "../commands.js";
test(
  "Windows restricted-token process denies read-only writes and confines workspace writes",
  { skip: process.platform !== "win32" },
  async () => {
    const parent = await mkdtemp(path.join(os.tmpdir(), "linope-acl-native-")),
      workspace = path.join(parent, "workspace");
    await mkdir(workspace);
    try {
      const denied = path.join(workspace, "readonly.txt"),
        readonly = createCommands({
          mode: "read-only",
          scope: "workspace",
          workspace_root: workspace,
          cwd: workspace,
        });
      const read = await readonly.run(
        [
          process.execPath,
          "-e",
          `try{require('fs').writeFileSync(${JSON.stringify(denied)},'bad');console.log('WRITE_ALLOWED')}catch{console.log('WRITE_DENIED')}`,
        ],
        { cwd: workspace, timeoutMs: 15000 },
      );
      assert.equal(read.exitCode, 0, read.stderr);
      assert.match(read.stdout, /WRITE_DENIED/);
      const allowed = path.join(workspace, "allowed.txt"),
        outside = path.join(parent, "outside.txt"),
        write = createCommands({
          mode: "workspace-write",
          scope: "workspace",
          workspace_root: workspace,
          cwd: workspace,
          writable_roots: [workspace],
        });
      const result = await write.run(
        [
          process.execPath,
          "-e",
          `const fs=require('fs');fs.writeFileSync(${JSON.stringify(allowed)},'ok');try{fs.writeFileSync(${JSON.stringify(outside)},'bad');console.log('ESCAPED')}catch{console.log('CONFINED')}`,
        ],
        { cwd: workspace, timeoutMs: 15000 },
      );
      assert.equal(result.exitCode, 0, result.stderr);
      assert.match(result.stdout, /CONFINED/);
      assert.equal(await readFile(allowed, "utf8"), "ok");
    } finally {
      await rm(parent, { recursive: true, force: true });
    }
  },
);
