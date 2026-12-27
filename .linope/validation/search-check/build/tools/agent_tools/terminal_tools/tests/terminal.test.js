import { test } from "node:test";
import assert from "node:assert/strict";
import { TerminalService } from "../terminal_plugin.js";
import { createCommands, runProcess } from "../../../../sandbox/commands.js";
import { ShellService } from "../../shell_tools/shell.js";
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
