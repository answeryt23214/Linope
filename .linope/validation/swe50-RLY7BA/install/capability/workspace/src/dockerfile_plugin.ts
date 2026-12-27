import { createHash } from "node:crypto";
import { mkdtemp, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { tmpdir } from "node:os";
export const DEFAULT_BASE_IMAGE = "node:24-slim",
  CONTAINER_WORKDIR = "/workspace",
  IMAGE_REPO = "sandbox-workspace";
export interface ImageOptions {
  base_image?: string;
  container_workdir?: string;
  extra_npm?: string[];
}
export function render_dockerfile(options: ImageOptions = {}): string {
  const image = options.base_image || DEFAULT_BASE_IMAGE,
    workdir = options.container_workdir || CONTAINER_WORKDIR;
  if (/[\r\n]/.test(image + workdir))
    throw new Error("Dockerfile values must be single-line");
  const lines = [`FROM ${image}`, `WORKDIR ${workdir}`];
  if (options.extra_npm?.length) {
    if (
      options.extra_npm.some(
        (name) => !/^(@[\w.-]+\/)?[\w.-]+(?:@[\w.^~*+\-]+)?$/.test(name),
      )
    )
      throw new Error("Invalid npm package specifier");
    lines.push(
      `RUN npm install --no-audit --no-fund ${options.extra_npm.join(" ")}`,
    );
  }
  return lines.join("\n") + "\n";
}
export function compute_image_tag(
  dockerfile: string,
  copy_files: Record<string, Uint8Array> = {},
): string {
  const hash = createHash("sha256").update("DOCKERFILE\0").update(dockerfile);
  for (const name of Object.keys(copy_files).sort())
    hash.update("\0FILE\0").update(name).update("\0").update(copy_files[name]);
  return `${IMAGE_REPO}:${hash.digest("hex").slice(0, 12)}`;
}
export async function prepare_build_context(
  options: ImageOptions = {},
): Promise<[string, string, Record<string, Uint8Array>]> {
  const dockerfile = render_dockerfile(options),
    folder = await mkdtemp(join(tmpdir(), "linope-workspace-build-"));
  await writeFile(join(folder, "Dockerfile"), dockerfile, "utf8");
  return [folder, compute_image_tag(dockerfile), {}];
}

export const PLUGIN_NAME = "sandbox_workspace_dockerfile";

export const PLUGIN_VERSION = "1.0";
