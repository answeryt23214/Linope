import { spawn, execFile } from "node:child_process";
import type { CapabilityContext, CommandResult, JsonObject } from "../types.js";
import { LocalSandbox } from "./sandbox-local/src/sandbox_local_plugin.js";
import { SandboxUnavailableError } from "./sandbox/src/sandbox_plugin.js";
export function killOwnedProcess(pid: number): void {
  if (process.platform === "win32")
    execFile(
      "taskkill",
      ["/PID", String(pid), "/T", "/F"],
      { windowsHide: true },
      () => {},
    );
  else
    try {
      process.kill(-pid, "SIGKILL");
    } catch {
      /* already exited */
    }
}
export async function runProcess(
  argv: string[],
  options: {
    cwd: string;
    timeoutMs: number;
    signal?: AbortSignal;
    env?: NodeJS.ProcessEnv;
  },
): Promise<CommandResult> {
  if (!argv.length) throw new Error("Empty command");
  options.signal?.throwIfAborted();
  return new Promise((resolve, reject) => {
    const child = spawn(argv[0], argv.slice(1), {
      cwd: options.cwd,
      env: options.env,
      windowsHide: true,
      detached: process.platform !== "win32",
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "",
      stderr = "",
      failure: Error | undefined;
    child.stdout.setEncoding("utf8");
    child.stderr.setEncoding("utf8");
    child.stdout.on("data", (s) => (stdout = (stdout + s).slice(-10_000_000)));
    child.stderr.on("data", (s) => (stderr = (stderr + s).slice(-10_000_000)));
    const stop = (error: Error) => {
        failure = error;
        if (child.pid) killOwnedProcess(child.pid);
      },
      abort = () => stop(new Error("Command cancelled"));
    options.signal?.addEventListener("abort", abort, { once: true });
    const timer = setTimeout(
      () => stop(new Error(`Command timed out after ${options.timeoutMs}ms`)),
      options.timeoutMs,
    );
    const cleanup = () => {
      clearTimeout(timer);
      options.signal?.removeEventListener("abort", abort);
    };
    child.once("error", (error) => {
      cleanup();
      reject(error);
    });
    child.once("close", (code) => {
      cleanup();
      if (failure) reject(failure);
      else resolve({ exitCode: code ?? -1, stdout, stderr });
    });
  });
}
/** Explicit local command dependency. This module creates no kernel or frontend connection. */
export function createCommands(
  policy: JsonObject,
  sandbox = new LocalSandbox(),
): NonNullable<CapabilityContext["commands"]> {
  const prepare = async (argv: string[], cwd: string) => {
    const wrapped =
      policy.mode === "danger-full-access"
        ? { argv, enforcement: "none", runner_failure_rules: [] }
        : await sandbox.confine(argv, { ...policy, cwd });
    return { ...wrapped, cwd, env: { ...process.env } };
  };
  return {
    prepare,
    async run(argv, options) {
      const permit = await prepare(argv, options.cwd),
        result = await runProcess(permit.argv, { ...options, env: permit.env });
      for (const rule of permit.runner_failure_rules) {
        const lines = result.stderr
          .toLowerCase()
          .split(/\r?\n/)
          .filter(
            (line) =>
              !rule.informational_lines?.some(
                (info) => line === info.toLowerCase(),
              ),
          );
        if (
          (!rule.allowed_exit_codes ||
            rule.allowed_exit_codes.includes(result.exitCode)) &&
          lines.some((line) =>
            rule.fatal_signatures.some((signature) =>
              line.includes(signature.toLowerCase()),
            ),
          )
        )
          throw new SandboxUnavailableError(
            String(policy.mode),
            result.stderr.trim(),
          );
      }
      return result;
    },
  };
}
