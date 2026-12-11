import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, rm, mkdir, writeFile, symlink } from "node:fs/promises";
import path from "node:path";
import os from "node:os";
import {
  resolve_policy,
  SandboxFileAccess,
} from "../../../../sandbox/access.js";
import { dispatch } from "../files.js";
test("file read/write/edit, hidden glob, blocked paths, permissions and directory escape", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "linope-files-"));
  try {
    const policy = await resolve_policy({
      scope: "workspace",
      mode: "workspace-write",
      cwd: root,
    });
    const context = { cwd: root, files: new SandboxFileAccess(policy) };
    const invoke = async (name: string, args: Record<string, unknown>) =>
      JSON.parse(await dispatch(name, args, {}, context));
    assert.equal(
      (await invoke("write", { file_path: "a.txt", content: "hello\nhello\n" }))
        .bytes,
      12,
    );
    assert.equal(
      (await invoke("read", { file_path: "a.txt", offset: 2, limit: 1 }))
        .content,
      "     2|hello",
    );
    assert.equal(
      (
        await invoke("edit", {
          file_path: "a.txt",
          old_string: "hello",
          new_string: "x",
        })
      ).success,
      false,
    );
    assert.equal(
      (
        await invoke("edit", {
          file_path: "a.txt",
          old_string: "hello",
          new_string: "x",
          replace_all: true,
        })
      ).replacements,
      2,
    );
    await writeFile(path.join(root, ".hidden"), "visible");
    await mkdir(path.join(root, ".git"));
    await writeFile(path.join(root, ".git", "config"), "secret");
    assert.deepEqual((await invoke("glob", { pattern: "*" })).files.sort(), [
      ".hidden",
      "a.txt",
    ]);
    assert.equal(
      (await invoke("read", { file_path: "../outside" })).success,
      false,
    );
    assert.equal(
      (await invoke("read", { file_path: ".git/config" })).success,
      false,
    );
    const readonly = {
      files: new SandboxFileAccess({
        ...policy,
        mode: "read-only",
        writable_roots: [],
      }),
    };
    assert.equal(
      JSON.parse(
        await dispatch(
          "write",
          { file_path: "a.txt", content: "deny" },
          {},
          readonly,
        ),
      ).success,
      false,
    );
    await symlink(
      path.dirname(root),
      path.join(root, "escape"),
      process.platform === "win32" ? "junction" : "dir",
    );
    assert.equal(
      (
        await invoke("write", {
          file_path: "escape/outside.txt",
          content: "deny",
        })
      ).success,
      false,
    );
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});
