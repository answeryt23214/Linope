import { test } from "node:test";
import assert from "node:assert/strict";
import {
  mkdtemp,
  rm,
  mkdir,
  writeFile,
  symlink,
  utimes,
} from "node:fs/promises";
import path from "node:path";
import os from "node:os";
import {
  resolve_policy,
  SandboxFileAccess,
} from "../../../../sandbox/access.js";
import { load as find } from "../find_plugin.js";
import { load as search, structuredGrep } from "../grep_plugin.js";
import { load as change } from "../edit_plugin.js";
import { load as read } from "../read_plugin.js";
import { load as write } from "../write_plugin.js";
import { load as editor } from "../str_replace_editor_plugin.js";
import { load as readImage } from "../read_image_plugin.js";
import { invoke } from "../../harness.js";
import { bindDependencies } from "../../../../file_system/dependencies.js";
import type { KernelClient } from "../../../../file_system/client.js";

test("the DSH registry enforces pre-execute decisions before file access", async () => {
  const tool = await import("@deepseek-ai/dsh-tool-fs");
  let reads = 0;
  const fs = {
    readRegular() {
      reads++;
      throw new Error("unexpected read");
    },
  };
  await assert.rejects(
    invoke(
      "read",
      { file_path: "blocked" },
      undefined,
      process.cwd(),
      { fs },
      (ctx) => {
        tool.apply(
          ctx,
          tool.Config({ write: false, edit: false, readImage: false }),
        );
        ctx.on("tools/pre-execute", async () => ({
          kind: "deny" as const,
          reason: "blocked by DSH policy",
        }));
      },
    ),
    /blocked by DSH policy/,
  );
  assert.equal(reads, 0);
});

test("file grants are request-local, constrained and never use RPC", async (t) => {
  const root = await mkdtemp(path.join(os.tmpdir(), "local-grants-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const controller = new AbortController();
  const workspace = {
    kind: "file",
    handle: "live",
    operations: ["read", "write", "stat", "list"],
  };
  const client = {
    call() {
      assert.fail("unexpected kernel RPC");
    },
  } as unknown as KernelClient;
  function context(target: string | null, ops = workspace.operations) {
    return bindDependencies(
      client,
      {
        pid: 1,
        instanceId: "a",
        generation: 1,
        kernelEpoch: "e",
        taskId: "t",
        requestId: "req",
        workspace: root,
        handles: { workspace },
        fileScope: {
          root,
          roots: [root],
          paths: null,
          writable: true,
          operations: ops,
          blocked: null,
          denied: [path.join(root, "secret.txt")],
          target: target ? path.join(root, target) : null,
        },
      },
      controller.signal,
    );
  }
  const a = context("a.txt"),
    b = context("b.txt");
  await Promise.all([
    a.files!.write("a.txt", "one"),
    b.files!.write("b.txt", "two"),
  ]);
  await a.files!.write("a.txt", "one two\n");
  const edits = await Promise.all(
    ["one", "two"].map((word) =>
      change(
        "tool",
        {
          file_path: "a.txt",
          old_string: word,
          new_string: word.toUpperCase(),
        },
        {},
        a,
      ),
    ),
  );
  assert(edits.every((v) => JSON.parse(v).success));
  const inserts = await Promise.all(
    ["A", "B"].map((new_str) =>
      editor(
        "tool",
        { path: "a.txt", command: "insert", insert_line: 0, new_str },
        {},
        a,
      ),
    ),
  );
  assert(inserts.every((v) => JSON.parse(v).success));
  assert.match(
    new TextDecoder().decode(await a.files!.read("a.txt")),
    /^(A\nB|B\nA)\nONE TWO/,
  );
  await a.files!.write("a.txt", "one");
  await assert.rejects(a.files!.write("b.txt", "bad"));
  await assert.rejects(context(null).files!.write("a.txt", "bad"));
  await assert.rejects(context(null, ["list"]).files!.read("a.txt"));
  await assert.rejects(context(null).files!.read("secret.txt"));
  await assert.rejects(context(null).files!.read(".linope/access.key"));
  const listOnly = context(null, ["list"]);
  const listing = JSON.parse(await find("tool", { path: "." }, {}, listOnly));
  assert.deepEqual(listing.entries, [
    { name: "a.txt", kind: "file" },
    { name: "b.txt", kind: "file" },
  ]);
  const namesOnly = context(null, ["list", "stat"]);
  const found = JSON.parse(
    await find("tool", { pattern: "*.txt" }, {}, namesOnly),
  );
  assert.deepEqual(found.files.sort(), ["a.txt", "b.txt"]);
  const edit = { file_path: "a.txt", old_string: "one", new_string: "$&" };
  assert.equal(JSON.parse(await change("tool", edit, {}, a)).replacements, 1);
  assert.equal(String(await a.files!.read("a.txt")), "$&");
  const patch = (file: string, text: string) =>
    change(
      "tool",
      {
        name: "apply_patch",
        arguments: {
          file_path: file,
          input: "*** Begin Patch\n" + text + "\n*** End Patch",
        },
      },
      {},
      a,
    ).then(JSON.parse);
  const update = "*** Update File: a.txt\n@@\n-$&\n+ok";
  assert.equal(
    (await patch("a.txt", update + "\n*** Add File: b.txt\n+x")).success,
    false,
  );
  assert.equal(
    (await patch("a.txt", update.replace("a.txt", "b.txt"))).success,
    false,
  );
  assert.equal((await patch("b.txt", update)).success, false);
  assert.equal(
    (await patch("a.txt", update + "\n@@\n-missing\n+bad")).success,
    false,
  );
  assert.equal((await patch("a.txt", "*** Delete File: a.txt")).success, false);
  assert.equal(String(await a.files!.read("a.txt")), "$&");
  assert.equal((await patch("a.txt", update)).success, true);
  assert.equal(String(await a.files!.read("a.txt")), "ok\n");
  workspace.operations = ["read"];
  await assert.rejects(a.files!.write("a.txt", "bad"), /not authorized/);
  controller.abort(new Error("cancelled"));
  await assert.rejects(a.files!.read("a.txt"), /cancelled/);
  assert.match(
    JSON.parse(await read("tool", { file_path: "a.txt" }, {}, a)).error,
    /cancelled/,
  );
});

test("DSH patch respects file identity, newlines and exclusive creation", async (t) => {
  const cwd = await mkdtemp(path.join(os.tmpdir(), "dsh-patch-"));
  t.after(() => rm(cwd, { recursive: true, force: true }));
  const files = new SandboxFileAccess(
    await resolve_policy({ cwd, mode: "workspace-write" }),
  );
  const apply = async (file_path: string, body: string) =>
    JSON.parse(
      await change(
        "tool",
        {
          name: "apply_patch",
          arguments: {
            input: "*** Begin Patch\n" + body + "\n*** End Patch",
            file_path,
          },
        },
        {},
        { cwd, files },
      ),
    );
  await files.write("x.ts", "\uFEFFone\r\ntwo\r\nthree\r\n");
  assert.equal(
    (await apply("x.ts", "*** Update File: x.ts\n@@\n-one\n+A\n@@\n-three\n+B"))
      .success,
    true,
  );
  assert.equal(String(await files.read("x.ts")), "\uFEFFA\r\ntwo\r\nB\r\n");
  assert.equal(
    (await apply("y.ts", "*** Add File: y.ts\n+created")).success,
    true,
  );
  assert.equal(
    (await apply("y.ts", "*** Add File: y.ts\n+again")).success,
    false,
  );
  assert.equal(
    (
      await apply(
        "y.ts",
        "*** Update File: y.ts\n*** Move to: z.ts\n@@\n-created\n+bad",
      )
    ).success,
    false,
  );
  assert.equal(String(await files.read("y.ts")), "created\n");
  const unchanged = JSON.parse(
    await change(
      "tool",
      {
        file_path: "y.ts",
        old_string: "created",
        new_string: "created",
      },
      {},
      { cwd, files },
    ),
  );
  assert.equal(unchanged.success, false);
  assert.match(unchanged.error, /must differ/);
  assert.equal(String(await files.read("y.ts")), "created\n");
});

test("DSH read windows, grep line numbers, filtering and result cap", async (t) => {
  const cwd = await mkdtemp(path.join(os.tmpdir(), "dsh-grep-"));
  t.after(() => rm(cwd, { recursive: true, force: true }));
  const files = new SandboxFileAccess(
    await resolve_policy({ cwd, mode: "workspace-write" }),
  );
  const ctx = { cwd, files };
  await files.write("a.ts", "A\r\nNeedle");
  await files.write("b.ts", "needle\n");
  await files.write("c.js", "needle\n");
  await files.write("empty", "");
  await mkdir(path.join(cwd, ".linope"));
  await writeFile(path.join(cwd, ".linope", "private.ts"), "needle");
  const grep = (args: Record<string, unknown>) => search("tool", args, {}, ctx);
  const hits = await grep({ pattern: "(?i)needle", include: "*.ts" });
  assert.deepEqual(hits.split("\n\n").sort(), [
    "Found 2 matches",
    "a.ts\nLine 2: Needle",
    "b.ts\nLine 1: needle",
  ]);
  assert.equal(await grep({ pattern: "--help" }), "No matches found");
  await mkdir(path.join(cwd, "empty-dir"));
  assert.equal(
    await grep({ pattern: "needle", path: "empty-dir" }),
    "No matches found",
  );
  assert.equal(
    JSON.parse(await grep({ pattern: "needle", path: ".linope" })).success,
    false,
  );
  assert.equal(JSON.parse(await grep({ pattern: "[" })).success, false);
  await files.write(
    "large",
    "x".repeat(2200) + "\n" + "candidate\n".repeat(2500),
  );
  const page = JSON.parse(await read("tool", { file_path: "large" }, {}, ctx));
  assert.equal(page.returned, 2000);
  assert.equal(page.next_offset, 2001);
  assert.match(page.content, /line truncated/);
  assert.equal(
    JSON.parse(await read("tool", { file_path: "large", offset: 1.5 }, {}, ctx))
      .success,
    false,
  );
  const capped = await grep({ path: "large", pattern: "candidate" });
  assert.equal(capped.match(/^Line /gm)?.length, 250);
  assert.match(capped, /narrow/i);
});

test("file read/write/edit, hidden files, blocked paths, permissions and directory escape", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "linope-files-"));
  try {
    const policy = await resolve_policy({
      scope: "workspace",
      mode: "workspace-write",
      cwd: root,
    });
    const context = { cwd: root, files: new SandboxFileAccess(policy) };
    const invoke = async (load: typeof read, args: Record<string, unknown>) =>
      JSON.parse(await load("tool", args, {}, context));
    assert.equal(
      (await invoke(write, { file_path: "a.txt", content: "hello\nhello\n" }))
        .bytes,
      12,
    );
    assert.equal(
      (await invoke(read, { file_path: "a.txt", offset: 2, limit: 1 })).content,
      "     2|hello",
    );
    assert.equal(
      (
        await invoke(change, {
          file_path: "a.txt",
          old_string: "hello",
          new_string: "x",
        })
      ).success,
      false,
    );
    assert.equal(
      (
        await invoke(change, {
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
    assert.deepEqual((await invoke(find, { pattern: "*" })).files.sort(), [
      ".hidden",
      "a.txt",
    ]);
    assert.equal(
      (await invoke(read, { file_path: "../outside" })).success,
      false,
    );
    assert.equal(
      (await invoke(read, { file_path: ".git/config" })).success,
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
        await write(
          "tool",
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
        await invoke(write, {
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

test("grep and find filter local entries, narrow fixed prefixes and propagate errors", async (t) => {
  const root = await mkdtemp(path.join(os.tmpdir(), "local-search-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const files = new SandboxFileAccess(await resolve_policy({ cwd: root }));
  const context = { files, cwd: root };
  const invoke = async (load: typeof find, args: Record<string, unknown>) =>
    JSON.parse(await load("tool", args, {}, context));
  await mkdir(path.join(root, "src", "nested.js"), { recursive: true });
  await writeFile(path.join(root, "src", "nested.js", "file.js"), "a\r\nmatch");
  await writeFile(path.join(root, "bin"), Buffer.from([255]));
  const noReads = t.mock.method(files, "read");
  const listing = t.mock.method(files, "list");
  assert.equal(
    (await invoke(find, { pattern: "src/nested.js/file.js" })).count,
    1,
  );
  assert.equal(listing.mock.callCount(), 0);
  assert.equal((await invoke(find, { pattern: "src/**/*.js" })).count, 1);
  assert.equal(path.relative(root, listing.mock.calls[0].arguments[0]), "src");
  assert.deepEqual((await invoke(find, { path: "src" })).entries, [
    { name: "nested.js", kind: "dir" },
  ]);
  assert.deepEqual((await invoke(find, { pattern: "file.js" })).files, [
    "src/nested.js/file.js",
  ]);
  assert.equal(noReads.mock.callCount(), 0);
  noReads.mock.restore();
  assert.deepEqual(
    (await invoke(structuredGrep, { pattern: "match" })).matches,
    {
      "src/nested.js/file.js": [{ line: 2, text: "match" }],
    },
  );
  assert.equal(
    (await invoke(structuredGrep, { pattern: "match", path: "bin" })).success,
    false,
  );
  for (const load of [structuredGrep, find])
    assert.equal(
      (await invoke(load, { path: "../escape", pattern: "*" })).success,
      false,
    );
  t.mock.method(files, "read", async () => {
    throw Error("access denied");
  });
  assert.match(
    (await invoke(structuredGrep, { pattern: "match" })).error,
    /access denied/,
  );
});

test("find returns the 100 most recently modified paths without reading content", async (t) => {
  const cwd = await mkdtemp(path.join(os.tmpdir(), "dsh-find-"));
  t.after(() => rm(cwd, { recursive: true, force: true }));
  const files = new SandboxFileAccess(await resolve_policy({ cwd }));
  await Promise.all(
    Array.from({ length: 101 }, async (_, i) => {
      const file = path.join(cwd, i + ".txt");
      await writeFile(file, "");
      await utimes(file, 1700000000 + i, 1700000000 + i);
    }),
  );
  t.mock.method(files, "read", async () => {
    throw Error("find tried to read a file");
  });
  const result = JSON.parse(
    await find("tool", { pattern: "*.txt" }, {}, { cwd, files }),
  );
  assert.equal(result.total, 101);
  assert.equal(result.truncated, true);
  assert.deepEqual(
    result.files,
    Array.from({ length: 100 }, (_, i) => 100 - i + ".txt"),
  );
});

test("native editor commands and image attachments use the authorized file", async (t) => {
  const cwd = await mkdtemp(path.join(os.tmpdir(), "dsh-files-"));
  t.after(() => rm(cwd, { recursive: true, force: true }));
  const files = new SandboxFileAccess(
    await resolve_policy({ cwd, mode: "workspace-write" }),
  );
  const edit = async (command: string, args: Record<string, unknown> = {}) =>
    JSON.parse(
      await editor(
        "tool",
        { command, path: "a.txt", ...args },
        {},
        { cwd, files },
      ),
    );
  assert.equal((await edit("create", { file_text: "before" })).success, true);
  assert.equal(
    (await edit("create", { file_text: "overwrite" })).success,
    false,
  );
  assert.equal(
    (await edit("str_replace", { old_str: "before", new_str: "after" }))
      .success,
    true,
  );
  assert.equal(
    (await edit("insert", { insert_line: 1, new_str: "next" })).success,
    true,
  );
  assert.equal(String(await files.read("a.txt")), "after\nnext");
  assert.match((await edit("view", { view_range: [2, -1] })).content, /next/);
  assert.match((await edit("view", { path: "." })).content, /a\.txt/);
  const image = async () =>
    JSON.parse(
      await readImage("tool", { file_path: "tile.png" }, {}, { cwd, files }),
    );
  await writeFile(
    path.join(cwd, "tile.png"),
    Buffer.from(
      "iVBORw0KGgoAAAANSUhEUgAAAAUAAAAFCAIAAAACDbGyAAAACXBIWXMAAAPoAAAD6AG1e1JrAAAAEUlEQVQImWP4z8CAjFA4ZPAB/XwY6G60uMcAAAAASUVORK5CYII=",
      "base64",
    ),
  );
  const result = await image();
  assert.deepEqual(
    [result.mediaType, result.width, result.height],
    ["image/png", 5, 5],
  );
  assert.equal(Buffer.from(result.data, "base64").length, result.bytes);
  await writeFile(path.join(cwd, "tile.png"), "invalid");
  assert.equal((await image()).success, false);
});
