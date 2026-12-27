import path from "node:path";
import { randomUUID } from "node:crypto";
import { DependencyUnavailable, object, failure, ok, } from "../../../types.js";
/** One explicit instance per owner; no PID, global session or kernel dependency. */
export class ShellService {
    context;
    cwd;
    jobs = new Map();
    constructor(context) {
        this.context = context;
    }
    dispose() {
        for (const job of this.jobs.values()) {
            if (job.status === "running") {
                job.controller.abort();
                job.status = "cancelled";
                job.finishedAt = Date.now();
            }
        }
    }
    async run(shell, args, params = {}, persistent = false) {
        if (!this.context.commands)
            throw new DependencyUnavailable("commands.run");
        const command = String(args.command || "");
        if (!command.trim())
            throw new Error("invalid command: expected a non-empty string");
        const cwd = path.resolve(String(params.workspace || this.context.cwd || process.cwd()), String(args.workdir || this.cwd || "."));
        const timeoutMs = Number(args.timeoutMs ??
            args.timeout_ms ??
            params.timeout_ms ??
            (args.timeout ? Number(args.timeout) * 1000 : 120000));
        if (!Number.isFinite(timeoutMs) || timeoutMs <= 0)
            throw new Error("timeout must be a positive number");
        const marker = `__LINOPE_CWD_${randomUUID().replaceAll("-", "")}__:`;
        const code = persistent
            ? `{ ${command}\n}; __linope_status=$?\nprintf '\\n${marker}%s\\n' "$(pwd -P)"\nexit $__linope_status`
            : command;
        const argv = shell === "pwsh"
            ? ["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", code]
            : ["bash", "-c", code];
        const execute = async () => {
            const result = await this.context.commands.run(argv, {
                cwd,
                timeoutMs,
                signal: this.context.signal,
            });
            let stdout = result.stdout;
            if (persistent) {
                const index = stdout.lastIndexOf(`\n${marker}`);
                if (index >= 0) {
                    this.cwd = stdout
                        .slice(index + marker.length + 1)
                        .split(/\r?\n/)[0]
                        .trim();
                    stdout = stdout.slice(0, index);
                }
            }
            let text = (stdout + result.stderr).slice(-30000);
            if (result.exitCode)
                text += `\n[exit code: ${result.exitCode}]`;
            return {
                text,
                exitCode: result.exitCode,
                ...(persistent ? { cwd: this.cwd || cwd } : {}),
            };
        };
        if (args.run_in_background) {
            const job = {
                id: randomUUID(),
                kind: shell,
                label: String(args.description || command),
                status: "running",
                startedAt: Date.now(),
                text: "",
                owner: this.context.owner?.instanceId || "",
                controller: new AbortController(),
            };
            this.jobs.set(job.id, job);
            void execute().then((result) => {
                Object.assign(job, result, {
                    status: result.exitCode ? "failed" : "completed",
                    finishedAt: Date.now(),
                });
            }, (error) => Object.assign(job, {
                status: "failed",
                detail: String(error),
                finishedAt: Date.now(),
            }));
            const { controller: _controller, ...visible } = job;
            return ok({ job: visible });
        }
        return ok(await execute());
    }
}
export async function loadShell(shell, kind, body, params = {}, context = {}, service, persistent = false) {
    if (kind !== "tool")
        throw new Error(`Unsupported resource kind: ${kind}`);
    try {
        return await (service || new ShellService(context)).run(shell, typeof body === "string"
            ? { command: body, description: body }
            : object(body), params, persistent);
    }
    catch (error) {
        return failure(error);
    }
}
