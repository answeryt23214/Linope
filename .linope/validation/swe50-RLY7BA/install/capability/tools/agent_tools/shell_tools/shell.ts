import path from "node:path";
import { randomUUID } from "node:crypto";
import { READ_ONLY } from "../../../sandbox/contracts.js";
import { createCommands } from "../../../sandbox/commands.js";
import {
  DependencyUnavailable,
  object,
  failure,
  ok,
  type CapabilityContext,
  type JsonObject,
} from "../../../types.js";
interface Job {
  id: string;
  kind: string;
  label: string;
  status: string;
  startedAt: number;
  text: string;
  owner: string;
  controller: AbortController;
  finishedAt?: number;
  detail?: string;
}
// Shell commands use the approved terminal operations without opening a PTY.
export async function managedCommand(context: CapabilityContext, cwd: string) {
  const { terminal, files, execution } = context;
  if (!terminal?.authorize || !files || !context.cwd || !execution?.requestId)
    throw new DependencyUnavailable("commands.run");
  const info = await files.stat(cwd);
  if (!info.is_dir)
    throw new Error("Shell workdir is not an authorized directory");
  for (const op of ["open", "send", "read", "close"]) terminal.authorize(op);
  return {
    cwd: info.path,
    commands: createCommands({ mode: READ_ONLY, workspace_root: context.cwd }),
  };
}

/** State belongs to the instance; authority and cancellation belong to each call. */
export class ShellService {
  private cwd: string | undefined;
  private pending: Promise<unknown> = Promise.resolve();
  private closed = false;
  readonly jobs = new Map<string, Job>();
  constructor(private context: CapabilityContext) {}
  dispose(): void {
    this.closed = true;
    for (const job of this.jobs.values()) {
      if (job.status === "running") {
        job.controller.abort();
        job.status = "cancelled";
        job.finishedAt = Date.now();
      }
    }
  }
  async run(
    shell: "bash" | "pwsh",
    args: JsonObject,
    params: JsonObject = {},
    persistent = false,
    context = this.context,
  ): Promise<string> {
    const run = () => this.execute(shell, args, params, persistent, context);
    if (!persistent || args.run_in_background) return run();
    const current = this.pending.catch(() => {}).then(run);
    this.pending = current;
    return current;
  }
  private async execute(
    shell: "bash" | "pwsh",
    args: JsonObject,
    params: JsonObject,
    persistent: boolean,
    context: CapabilityContext,
  ): Promise<string> {
    context.signal?.throwIfAborted();
    if (this.closed) throw new Error("Shell session closed");
    const command = String(args.command || "");
    if (!command.trim())
      throw new Error("invalid command: expected a non-empty string");
    const cwd = path.resolve(
      String(context.cwd || params.workspace || process.cwd()),
      String(args.workdir || (persistent && this.cwd) || "."),
    );
    const timeoutMs = Number(
      args.timeoutMs ??
        args.timeout_ms ??
        params.timeout_ms ??
        (args.timeout ? Number(args.timeout) * 1000 : 120000),
    );
    if (!Number.isFinite(timeoutMs) || timeoutMs <= 0)
      throw new Error("timeout must be a positive number");
    const marker = `__LINOPE_CWD_${randomUUID().replaceAll("-", "")}__:`;
    const code = persistent
      ? `{ ${command}\n}; __linope_status=$?\nprintf '\\n${marker}%s\\n' "$(pwd -P)"\nexit $__linope_status`
      : command;
    const argv =
      shell === "pwsh"
        ? ["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", code]
        : ["bash", "-c", code];
    const permit =
      !context.execution && context.commands
        ? { commands: context.commands, cwd }
        : await managedCommand(context, cwd);
    const execute = async (signal = context.signal) => {
      const result = await permit.commands.run(argv, {
        cwd: permit.cwd,
        timeoutMs,
        signal,
      });
      signal?.throwIfAborted();
      let stdout = result.stdout;
      if (persistent) {
        const index = stdout.lastIndexOf(`\n${marker}`);
        if (index >= 0) {
          if (!args.run_in_background && !this.closed)
            this.cwd = stdout
              .slice(index + marker.length + 1)
              .split(/\r?\n/)[0]
              .trim();
          stdout = stdout.slice(0, index);
        }
      }
      let text = (stdout + result.stderr).slice(-30000);
      if (result.exitCode) text += `\n[exit code: ${result.exitCode}]`;
      return {
        text,
        exitCode: result.exitCode,
        ...(persistent ? { cwd: this.cwd || cwd } : {}),
      };
    };
    if (args.run_in_background) {
      const job: Job = {
        id: randomUUID(),
        kind: shell,
        label: String(args.description || command),
        status: "running",
        startedAt: Date.now(),
        text: "",
        owner: context.owner?.instanceId || "",
        controller: new AbortController(),
      };
      this.jobs.set(job.id, job);
      void execute(
        context.signal
          ? AbortSignal.any([context.signal, job.controller.signal])
          : job.controller.signal,
      ).then(
        (result) => {
          Object.assign(job, result, {
            status: result.exitCode ? "failed" : "completed",
            finishedAt: Date.now(),
          });
        },
        (error) =>
          Object.assign(job, {
            status: "failed",
            detail: String(error),
            finishedAt: Date.now(),
          }),
      );
      const { controller: _controller, ...visible } = job;
      return ok({ job: visible });
    }
    return ok(await execute());
  }
}
export async function loadShell(
  shell: "bash" | "pwsh",
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
  service?: ShellService,
  persistent = false,
) {
  if (kind !== "tool") throw new Error(`Unsupported resource kind: ${kind}`);
  try {
    return await (service || new ShellService(context)).run(
      shell,
      typeof body === "string"
        ? { command: body, description: body }
        : object(body),
      params,
      persistent,
      context,
    );
  } catch (error) {
    return failure(error);
  }
}

export function createShell(
  shell: "bash" | "pwsh",
  context: CapabilityContext,
  persistent = false,
) {
  const service = new ShellService(context);
  return (
    kind: string,
    body: unknown,
    params: JsonObject = {},
    request = context,
  ) => loadShell(shell, kind, body, params, request, service, persistent);
}
