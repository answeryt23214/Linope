import path from "node:path";
import { randomUUID } from "node:crypto";
import { createCommands } from "../../../sandbox/commands.js";
import {
  DependencyUnavailable,
  object,
  failure,
  ok,
  type CapabilityContext,
  type JsonObject,
} from "../../../types.js";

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
    commands: createCommands(await files.commandPolicy()),
  };
}

/** Persistent bash state belongs to the instance; authority belongs to each call. */
export class ShellService {
  private cwd: string | undefined;
  private pending: Promise<unknown> = Promise.resolve();
  private closed = false;
  constructor(private context: CapabilityContext) {}
  dispose(): void {
    this.closed = true;
  }
  async run(
    args: JsonObject,
    params: JsonObject = {},
    context = this.context,
  ): Promise<string> {
    const current = this.pending
      .catch(() => {})
      .then(() => this.execute(args, params, context));
    this.pending = current;
    return current;
  }
  private async execute(
    args: JsonObject,
    params: JsonObject,
    context: CapabilityContext,
  ): Promise<string> {
    context.signal?.throwIfAborted();
    if (this.closed) throw new Error("Shell session closed");
    const command = String(args.command || "");
    if (!command.trim())
      throw new Error("invalid command: expected a non-empty string");
    const cwd = path.resolve(
      String(context.cwd || params.workspace || process.cwd()),
      String(args.workdir || this.cwd || "."),
    );
    const requested =
      args.timeoutMs ??
      args.timeout_ms ??
      params.timeout_ms ??
      (args.timeout == null ? null : Number(args.timeout) * 1000);
    const timeoutMs = requested === null ? null : Number(requested);
    if (timeoutMs !== null && (!Number.isFinite(timeoutMs) || timeoutMs <= 0))
      throw new Error("timeout must be a positive number");
    const marker = `__LINOPE_CWD_${randomUUID().replaceAll("-", "")}__:`;
    const code = `{ ${command}\n}; __linope_status=$?\nprintf '\\n${marker}%s\\n' "$(pwd -P)"\nexit $__linope_status`;
    const argv = ["bash", "-c", code];
    const permit =
      !context.execution && context.commands
        ? { commands: context.commands, cwd }
        : await managedCommand(context, cwd);
    if (!permit.commands.run) throw new DependencyUnavailable("commands.run");
    const result = await permit.commands.run(argv, {
      cwd: permit.cwd,
      timeoutMs,
      signal: context.signal,
    });
    context.signal?.throwIfAborted();
    let stdout = result.stdout;
    const index = stdout.lastIndexOf(`\n${marker}`);
    if (index >= 0) {
      if (!this.closed)
        this.cwd = stdout
          .slice(index + marker.length + 1)
          .split(/\r?\n/)[0]
          .trim();
      stdout = stdout.slice(0, index);
    }
    let text = (stdout + result.stderr).slice(-30000);
    if (result.exitCode) text += `\n[exit code: ${result.exitCode}]`;
    return ok({
      text,
      exitCode: result.exitCode,
      cwd: this.cwd || cwd,
    });
  }
}

export async function loadShell(
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
  service?: ShellService,
) {
  if (kind !== "tool") throw new Error(`Unsupported resource kind: ${kind}`);
  try {
    return await (service || new ShellService(context)).run(
      typeof body === "string" ? { command: body } : object(body),
      params,
      context,
    );
  } catch (error) {
    return failure(error);
  }
}

export function createShell(context: CapabilityContext) {
  const service = new ShellService(context);
  return (
    kind: string,
    body: unknown,
    params: JsonObject = {},
    request = context,
  ) => loadShell(kind, body, params, request, service);
}
