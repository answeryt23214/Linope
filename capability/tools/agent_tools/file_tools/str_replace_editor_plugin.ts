import path from "node:path";
import { schemas } from "../../schema.js";
import { ok, type CapabilityContext, type JsonObject } from "../../../types.js";
import { access, fileTool, invoke } from "../harness.js";

export const tool_schemas = () => schemas("tools.str_replace_editor");

async function str_replace_editor(
  args: JsonObject,
  context: CapabilityContext,
) {
  const files = access(context);
  if (typeof args.path !== "string" || !args.path.trim())
    throw new Error("path is required");
  if (
    !["view", "insert", "create", "str_replace"].includes(String(args.command))
  )
    throw new Error("Unknown editor command");
  for (const field of ["old_str", "new_str", "file_text"]) {
    if (args[field] != null && typeof args[field] !== "string")
      throw new TypeError(field + " must be a string");
  }
  const file = await files.resolve(
    args.path,
    args.command !== "view",
    context.cwd,
  );
  // Only listDir may descend into other targets. Reads and writes stay bound
  // to the one file authorized for this request.
  let original: Buffer | undefined;
  const fs = {
    resolve: () => ({ targetKey: file, displayPath: file }),
    async listDir(dir: { displayPath: string }) {
      return (await files.list(dir.displayPath)).map((entry) => ({
        name: entry.name,
        type: entry.isDirectory() ? "directory" : "file",
        target: { displayPath: path.join(dir.displayPath, entry.name) },
      }));
    },
    async stat() {
      try {
        const info = await files.stat(file);
        return {
          type: info.is_dir ? "directory" : "file",
          size: info.size,
          version: String(info.mtime_ms),
        };
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code === "ENOENT")
          return undefined;
        throw error;
      }
    },
    async readText() {
      original = await files.read(file);
      return new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(
        original,
      );
    },
    async writeText(
      _target: unknown,
      content: string,
      intent: { kind: string },
    ) {
      const create = intent.kind === "createIfAbsent";
      if (!create && (!original || !original.equals(await files.read(file))))
        throw new Error("File changed during edit. Read it again.");
      context.signal?.throwIfAborted();
      await files.write(file, content, undefined, create);
      return {
        operation: create ? "create" : "update",
        before: null,
        after: content,
      };
    },
  };
  const tool = await import("@deepseek-ai/dsh-tool-str-replace-editor");
  const { value } = await invoke<string>(
    "str_replace_editor",
    { ...args, path: file },
    context.signal,
    files.policy.cwd,
    { fs },
    (ctx) => tool.apply(ctx, tool.Config({})),
  );
  return ok({ path: file, command: args.command, content: value });
}

export const load = fileTool(
  str_replace_editor,
  (args) => args.command !== "view",
);

export const PLUGIN_NAME = "str_replace_editor";

export const PLUGIN_VERSION = "1.0";
