import * as nodeFs from "node:fs/promises";
import * as path from "node:path";
import { schemas } from "../../schema.js";
import { ok, type CapabilityContext, type JsonObject } from "../../../types.js";
import { access, fileTool, invoke } from "../harness.js";

export const tool_schemas = () => schemas("tools.read");

type Window = {
  offset: number;
  lines: { number: number; text: string }[];
  totalLines: number;
};

export async function readWindow(args: JsonObject, context: CapabilityContext) {
  const files = access(context);
  const file_path = String(args.file_path ?? args.path ?? "");
  const [tool, { fileOperation }] = await Promise.all([
    import("@deepseek-ai/dsh-tool-fs"),
    import("@deepseek-ai/dsh-util-file-operations"),
  ]);
  // DSH accepts a provider with readRegular. No extra stat grant is needed.
  const fs = {
    async readRegular(name: string) {
      const data = await files.read(name);
      // DSH's text operation checks the authorized bytes, not the extension.
      // It does not open a path or request a second filesystem grant.
      const { text } = await fileOperation(
        {
          op: "text",
          bytes: data,
          tail: new Uint8Array(),
          offset: 0,
          final: true,
          display: name,
        },
        {
          fs: nodeFs,
          path,
          platform: process.platform,
          cwd: files.policy.cwd,
          signal: context.signal,
        },
      );
      return {
        status: "file",
        target: { targetKey: name, displayPath: name },
        info: { type: "file", size: data.length },
        content: text,
      };
    },
    processPath: (target: { displayPath: string }) => target.displayPath,
  };
  // Preserve explicit large windows for Linope's process show line selectors.
  const config = tool.Config({ write: false, edit: false, readImage: false });
  if (typeof args.limit === "number" && args.limit > config.readLimit!) {
    const pages = Math.ceil(Math.min(args.limit, 10000) / config.readLimit!);
    config.readLimit = Math.min(args.limit, 10000);
    config.readMaxBytes = config.readMaxBytes! * pages;
  }
  const { value } = await invoke<Window>(
    "read",
    { ...args, file_path },
    context.signal,
    files.policy.cwd,
    { fs },
    (ctx) => tool.apply(ctx, config),
  );
  return value;
}

async function read(args: JsonObject, context: CapabilityContext) {
  const value = await readWindow(args, context);
  const returned = value.lines.length;
  const end = value.offset + returned - 1;
  return ok({
    path: String(args.file_path ?? args.path ?? ""),
    content: value.lines
      .map(({ number, text }) => String(number).padStart(6) + "|" + text)
      .join("\n"),
    lineCount: value.totalLines,
    returned,
    ...(end < value.totalLines ? { next_offset: end + 1 } : {}),
  });
}

export const load = fileTool(read);

export const PLUGIN_NAME = "read";

export const PLUGIN_VERSION = "1.0";
