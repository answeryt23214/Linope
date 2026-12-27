import { randomUUID } from "node:crypto";
import { createPty } from "./pty.js";
import { DependencyUnavailable, object, failure, ok, } from "../../../types.js";
/** Owns only terminals created by this instance; allocate one instance per caller. */
export class TerminalService {
    context;
    sessions = new Map();
    focused = "";
    constructor(context) {
        this.context = context;
    }
    get(id) {
        const session = this.sessions.get(String(id || this.focused));
        if (!session)
            throw new Error("terminal session not found");
        return session;
    }
    snapshot(s) {
        return {
            sessionId: s.id,
            name: s.name,
            type: s.type,
            cwd: s.cwd,
            status: s.closed ? "exited" : "running",
            exitCode: s.exitCode,
        };
    }
    async call(action, args = {}, signal) {
        signal?.throwIfAborted();
        if (action === "terminal_open") {
            if (!this.context.commands?.prepare)
                throw new DependencyUnavailable("commands.prepare");
            const type = String(args.type || "");
            if (!type)
                throw new Error("type is required");
            if (!["shell", "bash", "pwsh", "cmd"].includes(type))
                throw new Error(`terminal backend unavailable: ${type}`);
            const shell = type === "shell"
                ? process.platform === "win32"
                    ? "powershell.exe"
                    : "bash"
                : type === "cmd"
                    ? "cmd.exe"
                    : type;
            const permit = await this.context.commands.prepare([shell], String(args.cwd || this.context.cwd || process.cwd()));
            if (!permit.argv.length)
                throw new Error("Empty terminal launch command");
            const pty = await createPty(permit);
            let onExit;
            const exited = new Promise((resolve) => {
                onExit = resolve;
            });
            const s = {
                exited,
                id: randomUUID(),
                name: String(args.name || "main"),
                type,
                cwd: permit.cwd,
                pty,
                output: "",
                offset: 0,
                closed: false,
                lastOutput: Date.now(),
            };
            pty.onData((text) => {
                s.output = (s.output + text).slice(-1_000_000);
                s.lastOutput = Date.now();
                this.context.progress?.({
                    kind: "terminal.output",
                    sessionId: s.id,
                    text,
                });
            });
            pty.onExit(({ exitCode }) => {
                s.closed = true;
                s.exitCode = exitCode;
                onExit();
            });
            this.sessions.set(s.id, s);
            this.focused = s.id;
            return this.snapshot(s);
        }
        if (action === "terminal_list")
            return {
                sessions: [...this.sessions.values()].map((s) => this.snapshot(s)),
            };
        if (action === "terminal_close" && args.sessionId)
            action = "terminal_close_session";
        if ([
            "terminal_close",
            "terminal_desktop",
            "terminal_preview",
            "read_terminal",
            "close_terminal",
        ].includes(action))
            throw new Error(`terminal backend unavailable: ${action}`);
        if (action === "terminal_read_session")
            action = "terminal_read";
        const s = this.get(args.sessionId);
        if (action === "terminal_close_session") {
            await this.stop(s);
            this.sessions.delete(s.id);
            if (this.focused === s.id)
                this.focused = "";
            return { sessionId: s.id, closed: true };
        }
        if (action === "terminal_focus") {
            this.focused = s.id;
            return this.snapshot(s);
        }
        if (action === "terminal_preview" || action === "terminal_desktop")
            throw new Error(`terminal backend unavailable: ${action}`);
        if (action === "terminal_signal") {
            const name = String(args.signal || "interrupt");
            if (["interrupt", "SIGINT", "ctrl-c"].includes(name))
                s.pty.write("\x03");
            else if (["terminate", "SIGTERM", "kill", "SIGKILL"].includes(name))
                s.pty.kill(name === "kill" ? "SIGKILL" : "SIGTERM");
            else
                throw new Error(`unsupported signal: ${name}`);
            return this.snapshot(s);
        }
        if (action === "terminal_send") {
            if (s.closed)
                throw new Error("terminal session has exited");
            if (typeof args.text !== "string")
                throw new Error("text must be a string");
            s.pty.write(args.text + (args.submit === false ? "" : "\r"));
            if (args.run_in_background)
                return { ...this.snapshot(s), jobId: randomUUID() };
            const deadline = Date.now() + Number(args.timeoutMs ?? 10000);
            s.lastOutput = Date.now();
            while (!s.closed &&
                Date.now() < deadline &&
                Date.now() - s.lastOutput < 200) {
                signal?.throwIfAborted();
                await new Promise((resolve) => setTimeout(resolve, 25));
            }
        }
        else if (action !== "terminal_read")
            throw new Error(`unknown terminal action: ${action}`);
        const output = s.output.split(/\r?\n/), end = Math.max(0, output.length - Math.max(0, Number(args.offset) || 0)), start = Math.max(0, end - Math.max(1, Math.min(2000, Number(args.count) || 500)));
        const text = action === "terminal_read"
            ? output.slice(start, end).join("\n")
            : s.output.slice(s.offset);
        s.offset = s.output.length;
        return { ...this.snapshot(s), text };
    }
    async stop(s) {
        if (!s.closed)
            s.pty.kill();
        let timer;
        try {
            await Promise.race([
                s.exited,
                new Promise((_, reject) => {
                    timer = setTimeout(() => reject(new Error("Terminal process did not exit after close")), 5000);
                }),
            ]);
        }
        finally {
            if (timer)
                clearTimeout(timer);
            await s.pty.dispose();
        }
    }
    async close() {
        await Promise.all([...this.sessions.values()].map((s) => this.stop(s)));
        this.sessions.clear();
        this.focused = "";
    }
}
export async function load(kind, body, _params = {}, context = {}) {
    if (kind !== "tool")
        throw new Error(`Unsupported resource kind: ${kind}`);
    try {
        if (!context.commands)
            throw new DependencyUnavailable("commands.run");
        const args = object(body), command = String(args.command || "");
        if (!command.trim())
            throw new Error("command is required");
        const result = await context.commands.run(process.platform === "win32"
            ? ["powershell.exe", "-NoProfile", "-Command", command]
            : ["bash", "-c", command], {
            cwd: String(args.workdir || context.cwd || process.cwd()),
            timeoutMs: Number(args.timeout ?? 120) * 1000,
            signal: context.signal,
        });
        return ok({
            output: result.stdout + result.stderr,
            exit_code: result.exitCode,
        });
    }
    catch (error) {
        return failure(error);
    }
}
export const PLUGIN_NAME = "terminal";
export const PLUGIN_VERSION = "1.0";
