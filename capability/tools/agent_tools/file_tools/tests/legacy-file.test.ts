import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, writeFile, rm } from "node:fs/promises";
import { join } from "node:path";
import os from "node:os";
import { create, FileTools, truncate_to_char_budget } from "../file_plugin.js";
import {
  SandboxFileAccess,
  resolve_policy,
} from "../../../../sandbox/access.js";

test("DSH text detection and character clipping preserve file_ops protections", async (t) => {
  const cwd = await mkdtemp(join(os.tmpdir(), "file-ops-text-"));
  t.after(() => rm(cwd, { recursive: true, force: true }));
  const files = new SandboxFileAccess(
    await resolve_policy({ cwd, mode: "workspace-write" }),
  );
  const plugin = create({ cwd, files });
  await files.write("binary.txt", "not\u0000text");
  await files.write("plain.bin", "text");
  await assert.rejects(files.write("credentials.json", "{}"), /blocked/);
  await assert.rejects(
    plugin.read_file_tool({ path: "binary.txt" }),
    /binary file/,
  );
  await assert.rejects(
    plugin.read_file_tool({ path: "credentials.json" }),
    /blocked/,
  );
  assert.equal(
    (await plugin.read_file_tool({ path: "plain.bin" })).content,
    "1|text",
  );
  assert.deepEqual(truncate_to_char_budget("1|😀tail", 3), ["1|", 1, true]);
  assert.deepEqual(truncate_to_char_budget("1|a\n2|b\n3|c", 7), [
    "1|a\n2|b",
    2,
    true,
  ]);
});

test(
  "file_ops reuses one instance across DSH writes, reads, patches and searches",
  { timeout: 15000 },
  async (t) => {
    const cwd = await mkdtemp(join(os.tmpdir(), "linope-combined-"));
    t.after(() => rm(cwd, { recursive: true, force: true }));
    const files = new SandboxFileAccess(
      await resolve_policy({ cwd, mode: "workspace-write" }),
    );
    const plugin = create({ cwd, files });
    const run = async (name: string, args: Record<string, unknown>) =>
      JSON.parse(await plugin.load("tool", { name, arguments: args }));
    const path = "combined.txt";
    const content = "before\ntoken=private";
    assert.equal(
      (await run("write_file", { path, content })).bytes_written,
      Buffer.byteLength(content),
    );
    assert.equal(
      (await run("read_file", { path })).content,
      "1|before\n2|token=[REDACTED]",
    );
    assert.equal((await run("read_file", { path })).unchanged, true);
    const patch = await run("patch", {
      path,
      old_string: "before",
      new_string: "after",
    });
    assert.equal(patch.replacements, 1);
    assert.match((await run("read_file", { path })).content, /^1\|after/);
    const result = await run("search_files", {
      pattern: "after|token",
      limit: 1,
      offset: 1,
    });
    assert.equal(result.total_count, 2);
    assert.equal(result.matches[0].content, "token=[REDACTED]");
  },
);

test("file_ops preserves read budgets, dedup and stale warnings", async () => {
  const folder = await mkdtemp(join(os.tmpdir(), "linope-file-ops-"));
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
    await writeFile(join(folder, "a.txt"), "external");
    const result = await files.write_file_tool({
      path: "a.txt",
      content: "new",
    });
    assert.match(String(result._warning), /modified/);
    const updated = await files.read_file_tool({ path: "a.txt" });
    assert.match(String(updated.content), /new/);
    await assert.rejects(
      files.patch_tool({ mode: "patch", patch: "..." }),
      /requires path/,
    );
  } finally {
    await rm(folder, { recursive: true, force: true });
  }
});

test("file_ops uses DSH read, edit and single-file apply_patch semantics", async (t) => {
  const cwd = await mkdtemp(join(os.tmpdir(), "file-ops-edit-"));
  t.after(() => rm(cwd, { recursive: true, force: true }));
  const files = new SandboxFileAccess(
    await resolve_policy({ cwd, mode: "workspace-write" }),
  );
  const plugin = create({ cwd, files });
  const path = "a.txt";
  await files.write(path, "x".repeat(2200) + "\nitem\nitem\n");
  const first = await plugin.read_file_tool({ path, limit: 1 });
  assert.match(String(first.content), /line truncated/);
  assert.equal(first.next_offset, 2);
  await assert.rejects(
    plugin.patch_tool({ path, old_string: "item", new_string: "item" }),
    /must differ/,
  );
  const edit = await plugin.patch_tool({
    path,
    old_string: "item",
    new_string: "updated",
    replace_all: true,
  });
  assert.equal(edit.replacements, 2);
  const patch = (path: string, body: string) =>
    plugin.patch_tool({
      mode: "patch",
      path,
      patch: `*** Begin Patch\n${body}\n*** End Patch`,
    });
  assert.equal(
    (await patch("b.txt", "*** Add File: b.txt\n+one")).operation,
    "add",
  );
  await plugin.read_file_tool({ path: "b.txt" });
  const update = "*** Update File: b.txt\n@@\n-one\n+two";
  await assert.rejects(patch(path, update), /must match/);
  await assert.rejects(
    patch("b.txt", update + "\n*** Add File: c.txt\n+bad"),
    /one apply_patch/,
  );
  await assert.rejects(
    patch("b.txt", "*** Delete File: b.txt"),
    /Only Add File/,
  );
  assert.equal((await patch("b.txt", update)).operation, "update");
  assert.equal(
    (await plugin.read_file_tool({ path: "b.txt" })).content,
    "1|two",
  );
});

test("file_ops uses DSH grep and glob, paging before rendering caps", async (t) => {
  const cwd = await mkdtemp(join(os.tmpdir(), "file-ops-search-"));
  t.after(() => rm(cwd, { recursive: true, force: true }));
  const files = new SandboxFileAccess(
    await resolve_policy({ cwd, mode: "workspace-write" }),
  );
  const plugin = create({ cwd, files });
  await files.write("src/main.ts", "Needle\n".repeat(255));
  await files.write("src/main.js", "Needle\n");
  const query = { pattern: "(?i)needle", path: "src", file_glob: "*.ts" };
  const result = await plugin.search_tool({ ...query, offset: 250, limit: 1 });
  assert.equal(result.total_count, 255);
  assert.deepEqual(result.matches, [
    { path: join(cwd, "src", "main.ts"), line: 251, content: "Needle" },
  ]);
  assert.deepEqual(
    (await plugin.search_tool({ ...query, output_mode: "count" })).matches,
    [{ path: join(cwd, "src", "main.ts"), count: 255 }],
  );
  t.mock.method(files, "read", async () => {
    throw new Error("glob must not read contents");
  });
  const names = await plugin.search_tool({
    target: "files",
    path: "src",
    pattern: "*.{ts,js}",
    file_glob: "*.js",
  });
  assert.deepEqual(names.matches, [{ path: join(cwd, "src", "main.js") }]);
  await assert.rejects(
    plugin.search_tool({ target: "files", pattern: "../*" }),
    /Invalid find pattern/,
  );
});
