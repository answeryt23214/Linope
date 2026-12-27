import { test } from "node:test";
import assert from "node:assert/strict";
import { writeFile, readFile, rm } from "node:fs/promises";
import { DockerWorkspace } from "../src/workspace_plugin.js";
import { DockerBackend } from "../src/backend_plugin.js";
import { render_dockerfile, compute_image_tag, prepare_build_context, } from "../src/dockerfile_plugin.js";
test("Node Dockerfile, stable content hash, build context and package validation", async () => {
    const text = render_dockerfile();
    assert.match(text, /FROM node:24-slim/);
    assert(!text.includes("python"));
    assert.equal(compute_image_tag(text), compute_image_tag(text));
    assert.notEqual(compute_image_tag(text, { a: Buffer.from("1") }), compute_image_tag(text, { a: Buffer.from("2") }));
    assert.throws(() => render_dockerfile({ extra_npm: ["x; touch /tmp/bad"] }));
    const [folder] = await prepare_build_context();
    try {
        assert.equal(await readFile(folder + "/Dockerfile", "utf8"), text);
    }
    finally {
        await rm(folder, { recursive: true, force: true });
    }
});
test("Docker CLI builds once, owns lifecycle and copies bytes without daemon", async () => {
    const calls = [];
    let data = Buffer.from("abc");
    const commands = {
        run: async (argv) => {
            calls.push(argv);
            if (argv[1] === "image")
                return { exitCode: 1, stdout: "", stderr: "" };
            if (argv[1] === "create")
                return { exitCode: 0, stdout: "container-id\n", stderr: "" };
            if (argv[1] === "exec")
                return {
                    exitCode: 0,
                    stdout: argv.at(-1) === "echo" ? "hello" : "",
                    stderr: "",
                };
            if (argv[1] === "cp") {
                if (argv[2].startsWith("container-id:"))
                    await writeFile(argv[3], data);
                else
                    data = await readFile(argv[2]);
            }
            return { exitCode: 0, stdout: "", stderr: "" };
        },
    };
    const workspace = new DockerWorkspace({
        commands,
        host_workdir: process.cwd(),
        env: { TEST: "yes" },
    });
    await workspace.initialize();
    await workspace.initialize();
    assert.equal(calls.filter((c) => c[1] === "create").length, 1);
    assert(calls.some((c) => c.includes("--mount")));
    const backend = workspace.get_backend();
    assert.equal((await backend.read_file("/workspace/a")).toString(), "abc");
    await backend.write_file("/workspace/a", Buffer.from("updated"));
    assert.equal((await backend.read_file("/workspace/a")).toString(), "updated");
    await workspace.close();
    assert.equal(workspace.is_alive, false);
    assert(calls.some((c) => c[1] === "rm" && c.includes("container-id")));
});
test("failed Docker builds include diagnostics; cache hits avoid build", async () => {
    const failed = new DockerWorkspace({
        commands: {
            run: async (argv) => ({
                exitCode: 1,
                stdout: "",
                stderr: argv[1] === "build" ? "build error tail" : "no image",
            }),
        },
    });
    await assert.rejects(failed.initialize(), /build error tail/);
    const calls = [];
    const cached = new DockerWorkspace({
        commands: {
            run: async (argv) => {
                calls.push(argv);
                return {
                    exitCode: 0,
                    stdout: argv[1] === "create" ? "id" : "",
                    stderr: "",
                };
            },
        },
    });
    await cached.initialize();
    await cached.close();
    assert(!calls.some((c) => c[1] === "build"));
});
test("Docker exec preserves timeout results and legacy workdir alias", async () => {
    const commands = {
        run: async () => {
            throw new Error("Command timed out after 100ms");
        },
    };
    const result = await new DockerBackend(commands, "id").exec_shell(["sleep", "9"], { timeout: 0.1 });
    assert.equal(result.exit_code, -1);
    assert.equal(result.stderr.toString(), "timed out");
    const workspace = new DockerWorkspace({ commands, workdir: process.cwd() });
    assert.equal(workspace.is_persistent, true);
});
