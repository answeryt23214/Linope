import type { Context } from "@deepseek-ai/cordis";
import type { LocalSubprocessRuntime } from "@deepseek-ai/dsh-subprocess-local";
import type { ToolBatchInput } from "@deepseek-ai/dsh-tools";
import { randomUUID } from "node:crypto";
import { mkdir, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import {
  DependencyUnavailable,
  failure,
  object,
  type CapabilityContext,
  type JsonObject,
} from "../../types.js";

export function access(context: CapabilityContext) {
  if (!context.files) throw new DependencyUnavailable("files.resolve");
  return context.files;
}

// Serialize mutations per canonical path, never caching a caller's grant.
const writes = new Map<string, Promise<unknown>>();
export async function withWriteLock<T>(
  context: CapabilityContext,
  name: unknown,
  run: (file: string) => Promise<T>,
) {
  const file = await access(context).resolve(
    String(name || "."),
    true,
    context.cwd,
  );
  const key = process.platform === "win32" ? file.toLowerCase() : file;
  const previous = writes.get(key) ?? Promise.resolve();
  const current = previous
    .catch(() => {})
    .then(() => {
      context.signal?.throwIfAborted();
      return run(file);
    });
  writes.set(key, current);
  try {
    return await current;
  } finally {
    if (writes.get(key) === current) writes.delete(key);
  }
}

export function fileTool(
  run: (args: JsonObject, context: CapabilityContext) => Promise<string>,
  mutates: boolean | ((args: JsonObject) => boolean) = false,
) {
  return async function load(
    kind: string,
    body: unknown,
    _params: JsonObject = {},
    context: CapabilityContext = {},
  ) {
    if (kind !== "tool") throw new Error(`Unsupported resource kind: ${kind}`);
    try {
      context.signal?.throwIfAborted();
      const args = object(body);
      if (typeof mutates === "function" ? mutates(args) : mutates)
        return await withWriteLock(context, args.file_path ?? args.path, () =>
          run(args, context),
        );
      return await run(args, context);
    } catch (error) {
      return failure(error);
    }
  };
}

// DSH local tools only see request-private copies, never the real workspace.
export async function withScratch<T>(run: (dir: string) => Promise<T>) {
  const dir = await mkdtemp(path.join(tmpdir(), "linope-dsh-"));
  try {
    return await run(dir);
  } finally {
    await rm(dir, { recursive: true, force: true, maxRetries: 3 });
  }
}

export async function stageEntries(
  entries: AsyncIterableIterator<string>,
  base: string,
  dir: string,
  copy: (source: string, dest: string) => Promise<void>,
) {
  const dirs = new Map<string, Promise<unknown>>();
  async function worker() {
    for await (const source of entries) {
      const relative = path.relative(base, source);
      if (
        relative === ".." ||
        relative.startsWith(".." + path.sep) ||
        path.isAbsolute(relative)
      )
        throw new Error("Search outside the workspace is not supported");
      const dest = path.join(dir, relative);
      const parent = path.dirname(dest);
      if (!dirs.has(parent))
        dirs.set(parent, mkdir(parent, { recursive: true }));
      await dirs.get(parent);
      await copy(source, dest);
    }
  }
  // Drain in-flight writes before removing the directory, including on abort.
  const jobs = await Promise.allSettled(Array.from({ length: 32 }, worker));
  for (const job of jobs) if (job.status === "rejected") throw job.reason;
}

// Only the subprocess lifecycle is process-wide. Never cache a request's
// working directory, file grants, terminal permissions or cancellation token.
let runtime: Promise<LocalSubprocessRuntime> | undefined;
export function subprocess() {
  return (runtime ??= Promise.all([
    import("@deepseek-ai/cordis"),
    import("@deepseek-ai/dsh-subprocess-local"),
  ]).then(
    ([{ Context }, { LocalSubprocessRuntime }]) =>
      new LocalSubprocessRuntime(new Context()),
  ));
}

// DSH owns registration, validation, execution hooks and output rendering.
// Most tools close over the current grants and use a fresh registry per call.
export async function invoke<T>(
  name: string,
  args: JsonObject,
  signal: AbortSignal | undefined,
  cwd: string,
  services: Record<string, unknown>,
  install: (ctx: Context) => void | Promise<void>,
  agent: object = { session: { header: {} } },
) {
  signal?.throwIfAborted();
  const ctx = await toolContext({
    ...services,
    workingDirectory: { ensure: () => cwd },
  });
  await install(ctx);
  return executeTool<T>(ctx, name, args, signal, agent);
}

export async function toolContext(services: Record<string, unknown>) {
  const [
    { Context },
    { ToolsService },
    { NativeToolRegistry },
    { SystemPrompt },
  ] = await Promise.all([
    import("@deepseek-ai/cordis"),
    import("@deepseek-ai/dsh-tools"),
    import("@deepseek-ai/dsh-tools/pipeline"),
    import("@deepseek-ai/dsh-system-prompt"),
  ]);
  const ctx = new Context();
  for (const [key, service] of Object.entries(services)) {
    ctx.provide(key);
    ctx.set(key, service);
  }
  ctx.set(
    "systemPrompt",
    new SystemPrompt(
      ctx,
      SystemPrompt.Config({ includeHarnessIdentity: false }),
    ),
  );
  ctx.set("tools", new ToolsService(ctx));
  ctx.tools.setRoot(new NativeToolRegistry());
  return ctx;
}

export async function executeTool<T>(
  ctx: Context,
  name: string,
  args: JsonObject,
  signal?: AbortSignal,
  agent?: object,
) {
  const { ToolCallId } = await import("@deepseek-ai/dsh-llm");
  signal?.throwIfAborted();
  const { results } = await ctx.tools.execute({
    calls: [
      {
        type: "tool-call",
        id: ToolCallId(randomUUID()),
        name,
        arguments: JSON.stringify(args),
      },
    ],
    signal: signal ?? new AbortController().signal,
    agent: agent as ToolBatchInput["agent"],
  });
  const { result } = results[0];
  if (result.isError) throw new Error(result.error.message);
  return {
    value: result.value as T,
    render: () =>
      result.content
        .filter((b) => b.type === "text")
        .map((b) => b.text)
        .join("\n"),
  };
}
