import path from "node:path";
import { mkdtemp, readFile, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import type { CapabilityContext } from "../../types.js";
export class ExecResult {
  constructor(
    readonly exit_code: number,
    readonly stdout: Buffer,
    readonly stderr: Buffer,
  ) {}
  ok() {
    return this.exit_code === 0;
  }
}
export class DockerBackend {
  constructor(
    readonly commands: NonNullable<CapabilityContext["commands"]>,
    readonly container: string,
    readonly workdir = "/workspace",
  ) {}
  async getcwd() {
    return this.workdir;
  }
  join_path(...parts: string[]) {
    return path.posix.join(...parts);
  }
  async exec_shell(
    command: string[],
    options: { cwd?: string; timeout?: number; signal?: AbortSignal } = {},
  ): Promise<ExecResult> {
    const result = await this.commands
      .run(
        [
          "docker",
          "exec",
          "-w",
          options.cwd || this.workdir,
          this.container,
          ...command,
        ],
        {
          cwd: process.cwd(),
          timeoutMs: (options.timeout ?? 300) * 1000,
          signal: options.signal,
        },
      )
      .catch((error: unknown) => {
        if (
          /timed out|timeout/i.test(
            error instanceof Error ? error.message : String(error),
          )
        )
          return { exitCode: -1, stdout: "", stderr: "timed out" };
        throw error;
      });
    return new ExecResult(
      result.exitCode,
      Buffer.from(result.stdout),
      Buffer.from(result.stderr),
    );
  }
  private async copy(source: string, destination: string): Promise<void> {
    const result = await this.commands.run(
      ["docker", "cp", source, destination],
      { cwd: process.cwd(), timeoutMs: 300000 },
    );
    if (result.exitCode)
      throw new Error(result.stderr || `docker cp failed (${result.exitCode})`);
  }
  async read_file(file: string): Promise<Buffer> {
    const folder = await mkdtemp(path.join(tmpdir(), "linope-docker-get-"));
    try {
      const destination = path.join(folder, "payload");
      await this.copy(`${this.container}:${file}`, destination);
      return await readFile(destination);
    } finally {
      await rm(folder, { recursive: true, force: true });
    }
  }
  async write_file(file: string, data: Uint8Array): Promise<void> {
    const folder = await mkdtemp(path.join(tmpdir(), "linope-docker-put-"));
    try {
      const source = path.join(folder, "payload");
      await writeFile(source, data);
      const created = await this.exec_shell([
        "mkdir",
        "-p",
        path.posix.dirname(file),
      ]);
      if (!created.ok()) throw new Error(created.stderr.toString());
      await this.copy(source, `${this.container}:${file}`);
    } finally {
      await rm(folder, { recursive: true, force: true });
    }
  }
}
export const build_backend = (
  commands: NonNullable<CapabilityContext["commands"]>,
  container: string,
  workdir: string,
) => new DockerBackend(commands, container, workdir);

export const PLUGIN_NAME = "sandbox_workspace_backend";

export const PLUGIN_VERSION = "1.0";
