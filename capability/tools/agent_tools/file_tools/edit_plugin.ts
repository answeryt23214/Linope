import { readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { schemas } from "../../schema.js";
import {
  object,
  ok,
  type CapabilityContext,
  type JsonObject,
} from "../../../types.js";
import { access, fileTool, invoke, withScratch } from "../harness.js";

export const tool_schemas = () => schemas("tools.edit");

// LocalFileSystem may perform its own reads, preflight and atomic renames.
// Give it a private copy and publish only through the request's file handle.
// Both tools.edit and tools.file_ops hold the target lock before calling DSH.
export async function mutateUnlocked(
  name: "edit" | "apply_patch",
  args: JsonObject,
  context: CapabilityContext,
) {
  const files = access(context);
  const file_path = String(args.file_path ?? args.path ?? "");
  if (!file_path.trim()) throw new Error("file_path is required");
  if (
    name === "edit" &&
    (typeof args.old_string !== "string" ||
      typeof args.new_string !== "string" ||
      (args.replace_all !== undefined && typeof args.replace_all !== "boolean"))
  )
    throw new Error(
      "edit expects string old_string and new_string, and optional boolean replace_all",
    );
  const target = await files.resolve(file_path, true);
  let operation = "edit";
  if (name === "apply_patch") {
    if (typeof args.input !== "string")
      throw new Error("apply_patch requires input");
    const { parsePatch } = await import("@deepseek-ai/dsh-fs-patch");
    const ops = parsePatch(args.input);
    if (ops.length !== 1) throw new Error("Use one apply_patch call per file");
    const op = ops[0];
    if (
      op.kind === "delete" ||
      (op.kind === "update" && op.moveTo !== undefined)
    )
      throw new Error("Only Add File and Update File are authorized");
    if (path.relative(target, await files.resolve(op.path, true)))
      throw new Error("Patch path must match file_path");
    operation = op.kind;
  }
  const [{ LocalFileSystem }, tool] = await Promise.all([
    import("@deepseek-ai/dsh-fs-local"),
    import("@deepseek-ai/dsh-tool-fs"),
  ]);
  return withScratch(async (dir) => {
    const copy = path.join(dir, "target");
    const before = operation === "add" ? undefined : await files.read(target);
    if (before) await writeFile(copy, before);
    // Never pass a user path to the local provider, including absolute paths.
    class SingleFile extends LocalFileSystem {
      override async resolve() {
        const resolved = await super.resolve(copy);
        return { ...resolved, displayPath: file_path };
      }
    }
    const { value } = await invoke<{ operations?: { status: string }[] }>(
      name,
      { ...args, file_path },
      context.signal,
      dir,
      {},
      (ctx) => {
        const fs = new SingleFile(ctx, LocalFileSystem.Config({ cwd: dir }));
        ctx.set("fs", fs);
        tool.apply(
          ctx,
          tool.Config({
            read: false,
            readImage: false,
            write: false,
            edit: name === "edit",
            applyPatch: name === "apply_patch",
          }),
        );
      },
    );
    if (name === "apply_patch" && value.operations?.[0]?.status !== "completed")
      throw new Error("Patch was not completed");
    let after = await readFile(copy, "utf8");
    // The DSH text provider decodes away an existing UTF-8 signature.
    if (
      before?.subarray(0, 3).equals(Buffer.from([0xef, 0xbb, 0xbf])) &&
      !after.startsWith("\uFEFF")
    )
      after = "\uFEFF" + after;
    if (before && !before.equals(await files.read(target)))
      throw new Error("File changed during edit. Read it again.");
    context.signal?.throwIfAborted();
    await files.write(target, after, undefined, operation === "add");
    return {
      path: file_path,
      operation,
      bytes: Buffer.byteLength(after),
      ...(name === "edit"
        ? {
            replacements: args.replace_all
              ? before!.toString().split(String(args.old_string)).length - 1
              : 1,
          }
        : {}),
    };
  });
}

const edit = fileTool(
  async (args, context) => ok(await mutateUnlocked("edit", args, context)),
  true,
);
const patch = fileTool(
  async (args, context) =>
    ok(await mutateUnlocked("apply_patch", args, context)),
  true,
);

export async function load(
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
) {
  if (kind !== "tool") throw new Error(`Unsupported resource kind: ${kind}`);
  const row = object(body);
  const name = row.name ?? "edit";
  if (name !== "edit" && name !== "apply_patch")
    throw new Error("Unknown edit operation");
  const execute = name === "edit" ? edit : patch;
  return execute(kind, row.arguments ?? row, params, context);
}

export const PLUGIN_NAME = "edit";

export const PLUGIN_VERSION = "1.0";
