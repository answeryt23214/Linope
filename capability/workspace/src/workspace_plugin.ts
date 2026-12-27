import { randomUUID } from "node:crypto";
import { rm } from "node:fs/promises";
import path from "node:path";
import {
  prepare_build_context,
  DEFAULT_BASE_IMAGE,
  CONTAINER_WORKDIR,
  type ImageOptions,
} from "./dockerfile_plugin.js";
import { DockerBackend } from "./backend_plugin.js";
import {
  DependencyUnavailable,
  type CapabilityContext,
  type JsonObject,
} from "../../types.js";
export { DEFAULT_BASE_IMAGE, CONTAINER_WORKDIR };
export class DockerWorkspace {
  readonly workspace_id: string;
  readonly workdir = CONTAINER_WORKDIR;
  readonly instructions =
    "Docker-based workspace at /workspace. File and command work runs inside the container.";
  is_alive = false;
  private backend: DockerBackend | undefined;
  private container: string | undefined;
  constructor(
    readonly options: ImageOptions & {
      commands: NonNullable<CapabilityContext["commands"]>;
      workspace_id?: string;
      host_workdir?: string;
      workdir?: string;
      env?: Record<string, string>;
    },
  ) {
    if (!options.commands) throw new DependencyUnavailable("commands.run");
    if (!options.host_workdir && options.workdir)
      options.host_workdir = options.workdir;
    this.workspace_id =
      options.workspace_id || randomUUID().replaceAll("-", "");
  }
  get is_persistent() {
    return Boolean(this.options.host_workdir);
  }
  get_backend() {
    if (!this.backend) throw new Error("workspace is not initialized");
    return this.backend;
  }
  async get_instructions() {
    return this.instructions;
  }
  private run(argv: string[], timeoutMs = 300000) {
    return this.options.commands.run(["docker", ...argv], {
      cwd: process.cwd(),
      timeoutMs,
    });
  }
  async initialize(): Promise<void> {
    if (this.is_alive) return;
    const [folder, tag] = await prepare_build_context(this.options);
    try {
      const inspect = await this.run(["image", "inspect", tag]);
      if (inspect.exitCode) {
        const build = await this.run(["build", "-t", tag, folder], 600000);
        if (build.exitCode)
          throw new Error(
            (build.stdout + build.stderr).slice(-4000) || "Docker build failed",
          );
      }
    } finally {
      await rm(folder, { recursive: true, force: true });
    }
    const args = [
      "create",
      "--name",
      `linope-${this.workspace_id}`,
      "-w",
      this.workdir,
    ];
    if (this.options.host_workdir)
      args.push(
        "--mount",
        `type=bind,source=${path.resolve(this.options.host_workdir)},target=${this.workdir}`,
      );
    for (const [key, value] of Object.entries(this.options.env || {}))
      args.push("-e", `${key}=${value}`);
    args.push(tag, "node", "-e", "setInterval(()=>{},2147483647)");
    const created = await this.run(args);
    if (created.exitCode)
      throw new Error(created.stderr || "Docker container creation failed");
    this.container = created.stdout.trim();
    if (!this.container) throw new Error("Docker returned no container id");
    try {
      const started = await this.run(["start", this.container]);
      if (started.exitCode)
        throw new Error(started.stderr || "Docker start failed");
      this.backend = new DockerBackend(
        this.options.commands,
        this.container,
        this.workdir,
      );
      const mkdir = await this.backend.exec_shell(
        ["mkdir", "-p", this.workdir],
        { cwd: "/" },
      );
      if (!mkdir.ok()) throw new Error(mkdir.stderr.toString());
      this.is_alive = true;
    } catch (error) {
      await this.close();
      throw error;
    }
  }
  async close(): Promise<void> {
    const container = this.container;
    if (
      process.platform === "linux" &&
      this.is_persistent &&
      this.backend &&
      process.getuid &&
      process.getgid
    ) {
      try {
        await this.backend.exec_shell(
          [
            "chown",
            "-R",
            `${process.getuid()}:${process.getgid()}`,
            this.workdir,
          ],
          { timeout: 10 },
        );
      } catch {
        /* still remove the owned container */
      }
    }
    this.backend = undefined;
    this.is_alive = false;
    if (container) {
      const result = await this.run(["rm", "-f", container]);
      if (result.exitCode)
        throw new Error(result.stderr || "Docker cleanup failed");
      this.container = undefined;
    }
  }
}
export async function load(
  kind: string,
  body: unknown,
  _params: JsonObject = {},
  context: CapabilityContext = {},
) {
  if (kind !== "sandbox") throw new Error(`Unsupported resource kind: ${kind}`);
  if (!context.commands) throw new DependencyUnavailable("commands.run");
  const options = body && typeof body === "object" ? (body as JsonObject) : {};
  const workspace = new DockerWorkspace({
    commands: context.commands,
    base_image:
      typeof options.base_image === "string" ? options.base_image : undefined,
    host_workdir:
      typeof options.host_workdir === "string"
        ? options.host_workdir
        : undefined,
  });
  await workspace.initialize();
  return workspace;
}

export const PLUGIN_NAME = "sandbox_workspace";

export const PLUGIN_VERSION = "1.0";
