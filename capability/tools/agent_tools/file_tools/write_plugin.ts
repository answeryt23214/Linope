import { schemas } from "../../schema.js";
import { ok, type CapabilityContext, type JsonObject } from "../../../types.js";
import { access, fileTool, invoke } from "../harness.js";

export const tool_schemas = () => schemas("tools.write");

// The caller holds the canonical file lock (write or file_ops).
export async function writeUnlocked(
  args: JsonObject,
  context: CapabilityContext,
) {
  const file_path = String(args.file_path ?? args.path ?? "");
  if (typeof args.content !== "string")
    throw new TypeError("content must be a string");
  const files = access(context);
  const file = await files.resolve(file_path, true, context.cwd);
  const fs = {
    resolve: () => ({ targetKey: file, displayPath: file }),
    processPath: () => file,
    async writeText(
      _target: unknown,
      content: string,
      intent?: { kind: string },
    ) {
      const create = intent?.kind === "createIfAbsent";
      context.signal?.throwIfAborted();
      await files.write(file, content, undefined, create);
      return {
        operation: create ? "create" : "update",
        before: null,
        after: content,
      };
    },
  };
  const tool = await import("@deepseek-ai/dsh-tool-fs");
  const { value } = await invoke<{ path: string }>(
    "write",
    { file_path, content: args.content },
    context.signal,
    files.policy.cwd,
    { fs },
    (ctx) =>
      tool.apply(
        ctx,
        tool.Config({
          read: false,
          write: true,
          edit: false,
          readImage: false,
        }),
      ),
  );
  return { path: value.path, bytes: Buffer.byteLength(args.content) };
}

export const load = fileTool(async (args, context) => {
  return ok(await writeUnlocked(args, context));
}, true);

export const PLUGIN_NAME = "write";

export const PLUGIN_VERSION = "1.0";
