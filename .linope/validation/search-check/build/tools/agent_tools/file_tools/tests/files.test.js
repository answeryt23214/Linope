import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, rm, mkdir, writeFile, symlink } from "node:fs/promises";
import path from "node:path";
import os from "node:os";
import { resolve_policy, SandboxFileAccess, } from "../../../../sandbox/access.js";
import { dispatch } from "../files.js";
import { bindDependencies } from "../../../../file_system/dependencies.js";
test("file read/write/edit, hidden glob, blocked paths, permissions and directory escape", async () => {
    const root = await mkdtemp(path.join(os.tmpdir(), "linope-files-"));
    try {
        const policy = await resolve_policy({
            scope: "workspace",
            mode: "workspace-write",
            cwd: root,
        });
        const context = { cwd: root, files: new SandboxFileAccess(policy) };
        const invoke = async (name, args) => JSON.parse(await dispatch(name, args, {}, context));
        assert.equal((await invoke("write", { file_path: "a.txt", content: "hello\nhello\n" }))
            .bytes, 12);
        assert.equal((await invoke("read", { file_path: "a.txt", offset: 2, limit: 1 }))
            .content, "     2|hello");
        assert.equal((await invoke("edit", {
            file_path: "a.txt",
            old_string: "hello",
            new_string: "x",
        })).success, false);
        assert.equal((await invoke("edit", {
            file_path: "a.txt",
            old_string: "hello",
            new_string: "x",
            replace_all: true,
        })).replacements, 2);
        await writeFile(path.join(root, ".hidden"), "visible");
        await mkdir(path.join(root, ".git"));
        await writeFile(path.join(root, ".git", "config"), "secret");
        assert.deepEqual((await invoke("glob", { pattern: "*" })).files.sort(), [
            ".hidden",
            "a.txt",
        ]);
        assert.equal((await invoke("read", { file_path: "../outside" })).success, false);
        assert.equal((await invoke("read", { file_path: ".git/config" })).success, false);
        const readonly = {
            files: new SandboxFileAccess({
                ...policy,
                mode: "read-only",
                writable_roots: [],
            }),
        };
        assert.equal(JSON.parse(await dispatch("write", { file_path: "a.txt", content: "deny" }, {}, readonly)).success, false);
        await symlink(path.dirname(root), path.join(root, "escape"), process.platform === "win32" ? "junction" : "dir");
        assert.equal((await invoke("write", {
            file_path: "escape/outside.txt",
            content: "deny",
        })).success, false);
    }
    finally {
        await rm(root, { recursive: true, force: true });
    }
});
test("kernel searches stay on authorized list, stat and read operations", async () => {
    const files = {
        resolve() {
            throw new Error("do not resolve");
        },
        async stat(file) {
            return { is_dir: file === "." || file === "src", path: file };
        },
        async list(file) {
            return file === "." ? ["src", ".git"] : ["file.ts"];
        },
        async read(file) {
            assert.equal(file, path.join("src", "file.ts"));
            return "hello\nworld";
        },
    };
    const invoke = async (name, pattern) => JSON.parse(await dispatch(name, { pattern }, {}, { files }));
    assert.deepEqual((await invoke("glob", "**/*.ts")).files, ["src/file.ts"]);
    assert.deepEqual((await invoke("grep", "world")).matches, {
        "src/file.ts": [{ line: 2, text: "world" }],
    });
});
test("search walks a nested workspace with granted operations and keeps ordinary reads in history", async () => {
    const calls = [];
    const tree = new Map([
        [".", ["src", ".linope", ".git"]],
        ["src", ["sub", "other.txt"]],
        ["src/sub", ["file.js"]],
    ]);
    const client = {
        async call(method, message) {
            assert.equal(method, "resource.operate");
            assert.equal(message.request_id, "test");
            assert.equal(message.handle, "grant");
            calls.push(message);
            const key = message.arguments.path.replaceAll("\\", "/");
            assert.ok(!key.startsWith(".git") && !key.startsWith(".linope"));
            if (message.operation === "stat")
                return { path: key, is_dir: tree.has(key) };
            if (message.operation === "list")
                return { entries: tree.get(key) };
            assert.equal(message.operation, "read");
            assert.equal(key, "src/sub/file.js");
            return { text: "first\r\nmatch\r\n" };
        },
    };
    const context = bindDependencies(client, {
        pid: 1,
        instanceId: "a",
        generation: 1,
        kernelEpoch: "k",
        taskId: "t",
        requestId: "test",
        handles: {
            workspace: {
                kind: "file",
                operations: ["list", "read", "stat"],
                handle: "grant",
            },
        },
    });
    const invoke = async (name, args) => JSON.parse(await dispatch(name, args, {}, context));
    const result = await invoke("grep", { pattern: "match", include: "*.js" });
    assert.deepEqual(result.matches, {
        "src/sub/file.js": [{ line: 2, text: "match" }],
    });
    assert.equal((await invoke("grep", { pattern: "absent", include: "*.js" })).count, 0);
    assert.equal((await invoke("grep", { path: "src/sub/file.js", pattern: "match" })).count, 1);
    assert.deepEqual((await invoke("glob", { pattern: "**/*.js", path: "src" })).files, ["sub/file.js"]);
    assert.ok(calls.every((c) => c.control === true));
    assert.equal((await invoke("read", { file_path: "src/sub/file.js" })).success, true);
    assert.equal(calls.at(-1)?.control, undefined);
    const denied = await invoke("write", { file_path: "x", content: "data" });
    assert.equal(denied.success, false);
    assert.match(denied.error, /not authorized/);
});
test("a denied or interrupted search is never reported as an empty result", async () => {
    const controller = new AbortController();
    let failure = "Access denied";
    const files = {
        resolve() {
            throw new Error("no path access");
        },
        async stat(file) {
            if (file.startsWith(".."))
                throw Error("outside root");
            return { is_dir: file === "." };
        },
        async list() {
            return ["file.txt"];
        },
        async read() {
            throw Error(failure);
        },
    };
    const invoke = async (name, root = ".") => JSON.parse(await dispatch(name, { path: root, pattern: "abc" }, {}, { files, signal: controller.signal }));
    for (const name of ["grep", "glob"])
        assert.equal((await invoke(name, "../escape")).success, false);
    assert.equal((await invoke("grep")).error, "Access denied");
    failure = "Request expired";
    assert.equal((await invoke("grep")).error, failure);
    failure = "stream did not contain valid UTF-8";
    assert.equal((await invoke("grep")).count, 0);
    assert.equal((await invoke("grep", "file.txt")).success, false);
    controller.abort(new Error("cancelled"));
    for (const name of ["grep", "glob"])
        assert.equal((await invoke(name)).error, "cancelled");
});
test("search bounds parallel lookups and traverses directories with file extensions", async () => {
    const names = Array.from({ length: 34 }, (_, i) => i + ".js");
    let active = 0, peak = 0;
    const stats = [];
    const files = {
        resolve() {
            throw Error("no raw paths");
        },
        async stat(file) {
            stats.push(file);
            return { is_dir: file === "." || file === "nested.js", path: file };
        },
        async list(file) {
            return file === "." ? [...names, "nested.js"] : ["leaf.js"];
        },
        async read(file) {
            active++;
            peak = Math.max(active, peak);
            await new Promise((resolve) => setImmediate(resolve));
            active--;
            if (file === "nested.js")
                throw Error("directory");
            return "needle";
        },
    };
    const result = JSON.parse(await dispatch("grep", { pattern: "needle" }, {}, { files }));
    assert.equal(result.count, 35);
    assert.equal(result.matches["nested.js/leaf.js"][0].line, 1);
    assert.ok(peak > 1 && peak < names.length);
    assert.ok(!stats.some((file) => names.includes(file)));
    const controller = new AbortController();
    const stopped = JSON.parse(await dispatch("grep", { pattern: "needle" }, {}, {
        signal: controller.signal,
        files: {
            ...files,
            async read() {
                controller.abort(new Error("stop during scan"));
                return "needle";
            },
        },
    }));
    assert.deepEqual(stopped, { success: false, error: "stop during scan" });
});
