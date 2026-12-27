import { test } from "node:test";
import assert from "node:assert/strict";
import { TerminalService } from "../terminal_plugin.js";
import { createCommands, runProcess } from "../../../../sandbox/commands.js";
import { ShellService } from "../../shell_tools/shell.js";
import * as bash from "../../shell_tools/bash_plugin.js";
import * as persistent from "../../shell_tools/bash_persistent_plugin.js";
import * as pwsh from "../../shell_tools/pwsh_plugin.js";
import { bindDependencies } from "../../../../file_system/dependencies.js";
import { descriptor } from "../../../../lp.js";
test("each Shell LP uses the current request and fails closed on a denied terminal operation", async () => {
    for (const [name, plugin] of [
        ["tools.bash", bash],
        ["tools.bash_persistent", persistent],
        ["tools.pwsh", pwsh],
    ]) {
        const resources = descriptor(name).resources;
        const handles = Object.fromEntries(resources.map((r) => [r.alias, { ...r, handle: r.alias + "-grant" }]));
        assert.equal(handles.workspace.kind, "file");
        assert.ok(!handles.workspace.operations.includes("write"));
        assert.equal(handles.terminal.kind, "terminal");
        const client = {
            call() {
                assert.fail("shell must not allocate placeholder sessions");
            },
        };
        const context = bindDependencies(client, {
            pid: 1,
            instanceId: "shell",
            generation: 1,
            kernelEpoch: "k",
            taskId: "t",
            requestId: "live",
            workspace: process.cwd(),
            fileScope: {
                root: process.cwd(),
                roots: null,
                paths: null,
                denied: [],
                operations: handles.workspace.operations,
                target: null,
                writable: false,
                blocked: null,
            },
            handles,
        });
        // Explicit local dependencies cannot bypass a managed request.
        context.commands = {
            run: async () => assert.fail("unexpected local execution"),
        };
        const load = plugin.create({});
        const invoke = async () => JSON.parse(await load("tool", { command: "echo test" }, {}, context));
        handles.terminal.operations = ["open", "send", "close"];
        assert.match((await invoke()).error, /not authorized: read/);
        handles.terminal.operations = ["open", "read", "close"];
        assert.match((await invoke()).error, /not authorized: send/);
        handles.workspace.operations = [];
        assert.match((await invoke()).error, /not authorized: stat/);
    }
});
test("DSH pwsh renders stdout, stderr and the exit code", {
    skip: process.platform !== "win32",
}, async () => {
    const run = pwsh.create({
        cwd: process.cwd(),
        commands: createCommands({ mode: "danger-full-access" }),
    });
    const result = JSON.parse(await run("tool", {
        command: "Write-Output 'out'; [Console]::Error.WriteLine('err'); exit 7",
        description: "Test command status and output",
    }));
    assert.equal(result.exitCode, 7);
    assert.match(result.text, /out\r?\n\[stderr\]\nerr\r?\n\[exit code: 7\]/);
    assert.equal(result.timedOut, false);
});
test("PTY open/send/read/close uses only the owning service", async () => {
    const commands = createCommands({ mode: "danger-full-access" }), context = { cwd: process.cwd(), commands }, terminal = new TerminalService(context), other = new TerminalService(context);
    try {
        const opened = await terminal.call("terminal_open", { type: "shell" });
        assert(opened.sessionId);
        await assert.rejects(other.call("terminal_read", { sessionId: opened.sessionId }), /not found/);
        await terminal.call("terminal_send", {
            sessionId: opened.sessionId,
            text: process.platform === "win32"
                ? "Write-Output 'LINOPE_PTY_TEST'"
                : "printf 'LINOPE_PTY_TEST\\n'",
            timeoutMs: 5000,
        });
        let output = "";
        for (let i = 0; i < 25; i++) {
            output = String((await terminal.call("terminal_read", { sessionId: opened.sessionId }))
                .text);
            if (output.includes("LINOPE_PTY_TEST"))
                break;
            await new Promise((resolve) => setTimeout(resolve, 100));
        }
        assert.match(output, /LINOPE_PTY_TEST/);
        await terminal.call("terminal_close_session", {
            sessionId: opened.sessionId,
        });
        assert.deepEqual((await terminal.call("terminal_list")).sessions, []);
    }
    finally {
        await terminal.close();
        await other.close();
    }
});
test("terminal and shell report missing dependencies and unsupported backends", async () => {
    await assert.rejects(new TerminalService({}).call("terminal_open", { type: "shell" }), /commands.prepare/);
    await assert.rejects(new TerminalService({
        commands: createCommands({ mode: "danger-full-access" }),
    }).call("terminal_open", { type: "docker" }), /unavailable/);
    await assert.rejects(new ShellService({}).run("pwsh", { command: "echo a" }), /commands.run/);
});
test("commands time out, cancel, and PowerShell output remains available", async () => {
    const cwd = process.cwd();
    await assert.rejects(runProcess([process.execPath, "-e", "setInterval(()=>{},1000)"], {
        cwd,
        timeoutMs: 200,
    }), /timed out/);
    const abort = new AbortController();
    setTimeout(() => abort.abort(), 150);
    await assert.rejects(runProcess([process.execPath, "-e", "setInterval(()=>{},1000)"], {
        cwd,
        timeoutMs: 10000,
        signal: abort.signal,
    }), /cancelled/);
    const shell = new ShellService({
        cwd,
        commands: createCommands({ mode: "danger-full-access" }),
    });
    const result = JSON.parse(await shell.run(process.platform === "win32" ? "pwsh" : "bash", {
        command: process.platform === "win32"
            ? "Write-Output 'shell-ok'"
            : "printf 'shell-ok'",
    }));
    assert.match(result.text, /shell-ok/);
});
test("persistent calls share cwd in order and cancellation does not change it", async () => {
    const seen = [];
    const shell = new ShellService({
        cwd: process.cwd(),
        commands: {
            run: async (argv, options) => {
                seen.push(options.cwd);
                const marker = argv.at(-1).match(/__LINOPE_CWD_\w+__:/)[0];
                await new Promise((resolve) => setTimeout(resolve, 10));
                return {
                    stdout: "\n" + marker + process.cwd() + "/other\n",
                    stderr: "",
                    exitCode: 0,
                };
            },
        },
    });
    await Promise.all(["first", "second"].map((command) => shell.run("bash", { command }, {}, true)));
    assert.equal(seen.length, 2);
    assert.match(seen[1], /other$/);
    shell.dispose();
    await assert.rejects(shell.run("bash", { command: "late" }, {}, true), /closed/);
});
