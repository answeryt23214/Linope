import { utimes, writeFile } from "node:fs/promises";
import path from "node:path";
import { inside, walk } from "../../../sandbox/access.js";
import { schemas } from "../../schema.js";
import { ok, type CapabilityContext, type JsonObject } from "../../../types.js";
import {
  access,
  fileTool,
  invoke,
  stageEntries,
  subprocess,
  withScratch,
} from "../harness.js";

export const tool_schemas = () => schemas("tools.find");

// A literal basename matches at any depth. Only narrow paths containing "/".
async function* candidates(
  root: string,
  pattern: string,
  context: CapabilityContext,
  singleFile?: string,
) {
  const files = access(context);
  const parts = pattern.split("/");
  if (parts.includes("..") || path.isAbsolute(pattern))
    throw new Error("Invalid find pattern");
  if (singleFile) {
    yield singleFile;
    return;
  }
  const prefix: string[] = [];
  while (pattern.includes("/") && parts.length && /^[\w .-]+$/.test(parts[0]))
    prefix.push(parts.shift()!);
  const start = path.join(root, ...prefix);
  if (!inside(root, start)) throw new Error("Invalid find prefix");
  if (prefix.length) {
    try {
      if (!(await files.stat(start)).is_dir) {
        if (!parts.length) yield start;
        return;
      }
    } catch (error) {
      if (
        ["ENOENT", "ENOTDIR"].includes(
          (error as NodeJS.ErrnoException).code ?? "",
        )
      )
        return;
      throw error;
    }
  }
  yield* walk(start, files);
}

async function find(args: JsonObject, context: CapabilityContext) {
  const requested = String(args.path ?? ".");
  const workspace = access(context);
  if (args.pattern === undefined) {
    const rows = await workspace.list(requested);
    return ok({
      path: requested,
      entries: rows.map((entry) => ({
        name: entry.name,
        kind: entry.isDirectory() ? "dir" : "file",
      })),
    });
  }
  const { paths, limit, incomplete } = await globSearch(args, context);
  const files = paths.slice(0, limit).map((p) => p.replaceAll(path.sep, "/"));
  return ok({
    path: requested,
    files,
    count: files.length,
    total: paths.length,
    truncated: paths.length > files.length,
    ...(incomplete ? { incomplete } : {}),
  });
}

// Both callers paginate DSH's full path list, not its rendered 100-item page.
export async function globSearch(
  args: JsonObject,
  context: CapabilityContext,
  allowFile = false,
) {
  if (typeof args.pattern !== "string" || !args.pattern.trim())
    throw new Error("Expected a non-empty pattern");
  const pattern = args.pattern.replaceAll("\\", "/");
  const workspace = access(context);
  const root = await workspace.stat(String(args.path ?? "."));
  if (!root.is_dir && !allowFile) throw new Error("Expected a directory");
  const base = root.is_dir ? root.path : path.dirname(root.path);
  const tool = await import("@deepseek-ai/dsh-tool-fs-search");
  return withScratch(async (dir) => {
    // Glob needs only names and modification times, never file contents.
    await stageEntries(
      candidates(base, pattern, context, root.is_dir ? undefined : root.path),
      base,
      dir,
      async (source, dest) => {
        context.signal?.throwIfAborted();
        const info = await workspace.stat(source);
        if (info.is_dir) return;
        await writeFile(dest, "");
        const time = new Date(info.mtime_ms);
        await utimes(dest, time, time);
      },
    );
    const services = { subprocess: await subprocess() };
    const glob = async (pattern: string) => {
      const { value } = await invoke<{ paths: string[]; incomplete?: string }>(
        "glob",
        { pattern },
        context.signal,
        dir,
        services,
        (ctx) =>
          tool.apply(ctx, tool.Config({ sampleOverCapGlobResults: false })),
      );
      return value;
    };
    const result = await glob(pattern);
    // Native DSH results are immutable; sort a copy, never the canonical value.
    let paths = result.paths.slice().reverse();
    let incomplete = result.incomplete;
    if (args.file_glob && args.file_glob !== pattern) {
      const filter = await glob(String(args.file_glob).replaceAll("\\", "/"));
      const allowed = new Set(filter.paths);
      paths = paths.filter((name) => allowed.has(name));
      incomplete ??= filter.incomplete;
    }
    return { base, paths, limit: tool.GLOB_MAX_RESULTS, incomplete };
  });
}

export const load = fileTool(find);

export const PLUGIN_NAME = "find";

export const PLUGIN_VERSION = "1.0";
