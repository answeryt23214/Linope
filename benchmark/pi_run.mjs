// node benchmark/pi_run.mjs --prepare | sab <id> [--submit-only|--score-only]
import { createTool } from "../capability/pi/src/core/tools/index.ts";
import { detectSupportedImageMimeType } from "../capability/pi/src/utils/mime.ts";
import { getPowerShellConfig, getShellConfig } from "../capability/pi/src/utils/shell.ts";
import { ok } from "../capability/dist/types.js";
import { run } from "./tool_host.mjs";

export async function invoke(name, args, ctx, execute) {
  const { files, signal, cwd } = ctx;
  const path = args.file_path ?? args.path ?? ".";
  let imageBytes;
  const access = (file) => files.resolve(file);
  const readFile = (file) => files.read(file);
  const writeFile = (file, text) => files.write(file, text);
  const shell = {
    async exec(command, _cwd, { onData, timeout }) {
      const config = name === "pwsh" ? getPowerShellConfig() : getShellConfig();
      const argv = [config.shell, ...(name === "pwsh" ? config.args : ["-c"]), command];
      const result = await execute(argv, timeout === undefined ? null : timeout * 1000);
      onData(Buffer.from(result.stdout + result.stderr));
      return { exitCode: result.exitCode };
    },
  };
  const options = {
    read: {
      operations: {
        access,
        readFile: (file) => imageBytes ?? readFile(file),
        detectImageMimeType: async (file) => {
          if (name !== "read_image") return null;
          imageBytes = await readFile(file);
          const mime = detectSupportedImageMimeType(imageBytes);
          if (!mime) throw Error("Expected a supported image");
          return mime;
        },
      },
    },
    write: { operations: { writeFile, mkdir: async () => {} } }, // files.write creates parents under the grant.
    edit: { operations: { access, readFile, writeFile } },
    ls: {
      operations: {
        exists: async (file) => Boolean(await files.stat(file)),
        stat: async (file) => {
          const info = await files.stat(file);
          return { isDirectory: () => info.is_dir };
        },
        readdir: async (dir) => (await files.list(dir)).map((entry) => entry.name),
      },
    },
    bash: { operations: shell },
    powershell: { operations: shell },
  };
  let tool = name;
  let input;
  switch (name) {
    case "read":
    case "read_image":
      tool = "read";
      input = { path, offset: args.offset, limit: args.limit };
      break;
    case "write":
      input = { path, content: args.content };
      break;
    case "edit":
      if (args.replace_all) throw Error("Pi edit requires a unique match");
      input = { path, edits: args.edits ?? [{ oldText: args.old_string, newText: args.new_string }] };
      break;
    case "find":
      tool = args.pattern === undefined ? "ls" : "find";
      input = { path, pattern: args.pattern, limit: args.limit };
      break;
    case "grep":
      input = { ...args, path, glob: args.glob ?? args.include };
      break;
    case "pwsh":
    case "bash":
      tool = name === "pwsh" ? "powershell" : "bash";
      input = {
        command: args.command,
        timeout: args.timeout ?? (args.timeoutMs == null ? undefined : args.timeoutMs / 1000),
      };
      break;
    default:
      throw Error("Unknown Pi tool");
  }
  const result = await createTool(tool, cwd, options).execute(ctx.execution.requestId, input, signal);
  const text = result.content.map((part) => part.text).join("\n");
  if (result.isError) throw Error(text || "Pi tool failed");
  if (name === "read_image") {
    const image = result.content.find((part) => part.type === "image");
    if (!image) throw Error(text || "Expected a supported image");
    return ok({ mediaType: image.mimeType, data: image.data });
  }
  if (name === "read") {
    const offset = args.offset ?? 1;
    const notice =
      /\n\n\[(?:Showing lines |\d+ more lines in file\.).*Use offset=(\d+) to continue\.\]$/.exec(text);
    const lines = notice ? text.slice(0, notice.index) : text;
    const content = lines
      .split("\n")
      .map((line, i) => offset + i + "|" + line)
      .join("\n");
    return ok({ path, content, next_offset: notice ? Number(notice[1]) : undefined });
  }
  return ok({ text });
}

if (import.meta.main) await run("pi", process.argv.slice(2));
