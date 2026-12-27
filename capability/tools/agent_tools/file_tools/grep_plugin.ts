import { mkdir, writeFile } from "node:fs/promises";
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

export const tool_schemas = () => schemas("tools.grep");

export async function grepSearch(args: JsonObject, context: CapabilityContext) {
  const files = access(context);
  const root = await files.stat(String(args.path ?? "."));
  const base = files.policy.cwd;
  if (!inside(base, root.path))
    throw new Error("Search outside the workspace is not supported");
  const tool = await import("@deepseek-ai/dsh-tool-fs-search");
  return withScratch(async (dir) => {
    const searchPath = path.join(dir, path.relative(base, root.path));
    if (root.is_dir) {
      await mkdir(searchPath, { recursive: true });
      await stageEntries(
        walk(root.path, files),
        base,
        dir,
        async (source, dest) => {
          context.signal?.throwIfAborted();
          await writeFile(dest, await files.read(source));
        },
      );
    } else {
      const data = await files.read(root.path);
      new TextDecoder("utf-8", { fatal: true }).decode(data);
      await mkdir(path.dirname(searchPath), { recursive: true });
      await writeFile(searchPath, data);
    }
    const result = await invoke<{
      matches: import("@deepseek-ai/dsh-tool-fs-search").GrepMatch[];
      incomplete?: string;
    }>(
      "grep",
      { ...args, path: searchPath },
      context.signal,
      dir,
      { subprocess: await subprocess() },
      (ctx) =>
        tool.apply(ctx, tool.Config({ sampleOverCapGlobResults: false })),
    );
    return {
      ...result.value,
      render: result.render,
      limit: tool.GREP_MAX_MATCHES,
    };
  });
}

async function grep(args: JsonObject, context: CapabilityContext) {
  const { matches, limit } = await grepSearch(args, context);
  const groups: Record<string, { line: number; text: string }[]> =
    Object.create(null);
  for (const row of matches.slice(0, limit))
    (groups[row.path.replaceAll(path.sep, "/")] ??= []).push({
      line: row.lineNumber,
      text: row.line,
    });
  return ok({
    path: String(args.path ?? "."),
    matches: groups,
    count: Math.min(limit, matches.length),
    truncated: matches.length > limit,
  });
}

export const structuredGrep = fileTool(grep);
export const load = fileTool(async (args, context) =>
  (await grepSearch(args, context)).render(),
);

export const PLUGIN_NAME = "grep";

export const PLUGIN_VERSION = "1.0";
