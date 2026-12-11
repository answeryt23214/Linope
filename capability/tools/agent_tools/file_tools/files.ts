import { readFile, writeFile, mkdir, stat, readdir } from "node:fs/promises";
import path from "node:path";
import { walk } from "../../../sandbox/access.js";
import {
  DependencyUnavailable,
  failure,
  ok,
  type CapabilityContext,
  type JsonObject,
} from "../../../types.js";

function fileAccess(context: CapabilityContext) {
  if (!context.files) throw new DependencyUnavailable("files.resolve");
  return context.files;
}
export async function target(
  value: unknown,
  write: boolean,
  params: JsonObject,
  context: CapabilityContext,
) {
  return fileAccess(context).resolve(
    String(value || "."),
    write,
    String(params.workspace || context.cwd || process.cwd()),
  );
}
export function lines(text: string): string[] {
  if (!text) return [];
  const result = text.split(/\r\n|\n|\r/);
  if (result.at(-1) === "") result.pop();
  return result;
}
const numbered = (text: string[], start: number) =>
  text.map((line, i) => `${String(start + i).padStart(6)}|${line}`).join("\n");
const utf8 = (data: Uint8Array) =>
  new TextDecoder("utf-8", { fatal: true }).decode(data);
export async function read(
  args: JsonObject,
  params: JsonObject,
  context: CapabilityContext,
): Promise<string> {
  const file = await target(
      args.file_path ?? args.path,
      false,
      params,
      context,
    ),
    all = lines(utf8(await readFile(file)));
  const start = Math.trunc(Number(args.offset ?? 1)),
    limit = Math.trunc(Number(args.limit ?? 2000));
  if (!Number.isFinite(start) || start < 1)
    throw new Error("offset must be a 1-based line number");
  if (!Number.isFinite(limit) || limit < 1)
    throw new Error("limit must be a positive integer");
  const sliced = all.slice(start - 1, start - 1 + limit);
  return ok({
    path: file,
    content: numbered(sliced, start),
    lineCount: all.length,
    returned: sliced.length,
  });
}
export async function write(
  args: JsonObject,
  params: JsonObject,
  context: CapabilityContext,
): Promise<string> {
  if (typeof args.content !== "string")
    throw new TypeError("content must be a string");
  const file = await target(args.file_path ?? args.path, true, params, context);
  await mkdir(path.dirname(file), { recursive: true });
  await writeFile(file, args.content, "utf8");
  return ok({ path: file, bytes: Buffer.byteLength(args.content) });
}
export async function edit(
  args: JsonObject,
  params: JsonObject,
  context: CapabilityContext,
): Promise<string> {
  const file = await target(
      args.file_path ?? args.path,
      false,
      params,
      context,
    ),
    text = utf8(await readFile(file));
  if (typeof args.old_string !== "string" || !args.old_string)
    throw new Error("old_string must be non-empty");
  if (typeof args.new_string !== "string")
    throw new Error("new_string must be a string");
  const count = text.split(args.old_string).length - 1;
  if (!count) throw new Error("old_string not found");
  if (!args.replace_all && count !== 1)
    throw new Error(`old_string must appear exactly once (found ${count})`);
  const destination = await target(file, true, params, context);
  await writeFile(
    destination,
    args.replace_all
      ? text.split(args.old_string).join(args.new_string)
      : text.replace(args.old_string, () => String(args.new_string)),
  );
  return ok({ path: file, replacements: args.replace_all ? count : 1 });
}
export async function list_dir(
  args: JsonObject,
  params: JsonObject,
  context: CapabilityContext,
): Promise<string> {
  const root = await target(args.path, false, params, context),
    entries: { name: string; kind: string }[] = [];
  for (const entry of await readdir(root, { withFileTypes: true })) {
    try {
      await fileAccess(context).resolve(path.join(root, entry.name), false);
      entries.push({
        name: entry.name,
        kind: entry.isDirectory() ? "dir" : "file",
      });
    } catch {
      /* blocked child */
    }
  }
  entries.sort(
    (a, b) =>
      (a.kind === b.kind ? 0 : a.kind === "dir" ? -1 : 1) ||
      a.name.toLowerCase().localeCompare(b.name.toLowerCase()),
  );
  return ok({ path: root, entries });
}
export function globRegex(pattern: string): RegExp {
  let source = "";
  for (let i = 0; i < pattern.length; i++) {
    const c = pattern[i];
    if (c === "*") {
      if (pattern[i + 1] === "*") {
        i++;
        if (pattern[i + 1] === "/") {
          i++;
          source += "(?:.*/)?";
        } else source += ".*";
      } else source += "[^/]*";
    } else if (c === "?") source += "[^/]";
    else source += c.replace(/[\\^$.*+?()[\]{}|]/g, "\\$&");
  }
  return new RegExp(`^${source}$`);
}
export async function glob(
  args: JsonObject,
  params: JsonObject,
  context: CapabilityContext,
): Promise<string> {
  const pattern = String(args.pattern || "").replaceAll("\\", "/");
  if (!pattern.trim())
    throw new Error("invalid pattern: expected a non-empty string");
  const root = await target(args.path, false, params, context),
    regex = globRegex(pattern.includes("/") ? pattern : `**/${pattern}`),
    found: { file: string; time: number }[] = [];
  for await (const file of walk(root, fileAccess(context))) {
    const rel = path.relative(root, file).replaceAll("\\", "/");
    if (regex.test(rel))
      found.push({ file: rel, time: (await stat(file)).mtimeMs });
  }
  found.sort((a, b) => b.time - a.time || a.file.localeCompare(b.file));
  const files = found.slice(0, 100).map((f) => f.file);
  return ok({
    path: root,
    files,
    count: files.length,
    total: found.length,
    truncated: found.length > 100,
  });
}
export async function grep(
  args: JsonObject,
  params: JsonObject,
  context: CapabilityContext,
): Promise<string> {
  if (!String(args.pattern || "").trim())
    throw new Error("invalid pattern: expected a non-empty string");
  const regex = new RegExp(String(args.pattern)),
    root = await target(args.path, false, params, context),
    directory = (await stat(root)).isDirectory();
  const include = args.include ? globRegex(String(args.include)) : null,
    groups: Record<string, { line: number; text: string }[]> = {};
  let count = 0;
  const candidates = directory
    ? walk(root, fileAccess(context))
    : (async function* () {
        yield root;
      })();
  outer: for await (const file of candidates) {
    if (include && !include.test(path.basename(file))) continue;
    let content: string;
    try {
      content = utf8(await readFile(file));
    } catch {
      continue;
    }
    const rel = path
      .relative(directory ? root : path.dirname(root), file)
      .replaceAll("\\", "/");
    for (const [i, line] of lines(content).entries())
      if (regex.test(line)) {
        (groups[rel] ??= []).push({ line: i + 1, text: line });
        if (++count >= 100) break outer;
      }
  }
  return ok({ path: root, matches: groups, count, truncated: count >= 100 });
}
export async function read_image(
  args: JsonObject,
  params: JsonObject,
  context: CapabilityContext,
): Promise<string> {
  const file = await target(
      args.file_path ?? args.path,
      false,
      params,
      context,
    ),
    suffix = path.extname(file).toLowerCase(),
    types: Record<string, string> = {
      ".png": "image/png",
      ".jpg": "image/jpeg",
      ".jpeg": "image/jpeg",
      ".webp": "image/webp",
      ".gif": "image/gif",
    };
  if (!types[suffix]) throw new Error(`unsupported image type: ${suffix}`);
  const data = await readFile(file);
  return ok({
    path: file,
    mediaType: types[suffix],
    bytes: data.length,
    ...(args.data === true ? { data: data.toString("base64") } : {}),
  });
}
export async function str_replace_editor(
  args: JsonObject,
  params: JsonObject,
  context: CapabilityContext,
): Promise<string> {
  const file = await target(args.path, false, params, context),
    command = String(args.command);
  if (command === "view") {
    if ((await stat(file)).isDirectory()) {
      const listing: string[] = [];
      for (const entry of (await readdir(file, { withFileTypes: true })).sort(
        (a, b) => a.name.localeCompare(b.name),
      )) {
        if (entry.name.startsWith(".")) continue;
        try {
          const child = await target(
            path.join(file, entry.name),
            false,
            params,
            context,
          );
          listing.push(entry.name + (entry.isDirectory() ? "/" : ""));
          if (entry.isDirectory())
            for (const nested of await readdir(child, {
              withFileTypes: true,
            })) {
              if (!nested.name.startsWith(".")) {
                await target(
                  path.join(child, nested.name),
                  false,
                  params,
                  context,
                );
                listing.push(
                  `  ${nested.name}${nested.isDirectory() ? "/" : ""}`,
                );
              }
            }
        } catch {
          /* blocked */
        }
      }
      return ok({ path: file, listing });
    }
    const all = lines(utf8(await readFile(file))),
      range = args.view_range as number[] | undefined;
    if (range && range.length !== 2)
      throw new Error("view_range must be [start, end]");
    const start = Math.max(range?.[0] ?? 1, 1),
      end = range?.[1] === -1 ? all.length : (range?.[1] ?? all.length);
    const content = numbered(all.slice(start - 1, end), start);
    return ok({
      path: file,
      content:
        content.length > 16000
          ? content.slice(0, 16000) + "<response clipped>"
          : content,
    });
  }
  if (command === "create") {
    try {
      await stat(file);
      throw new Error(`create refused: file already exists: ${file}`);
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
    }
    if (typeof args.file_text !== "string")
      throw new Error("create requires file_text");
    const destination = await target(args.path, true, params, context);
    await mkdir(path.dirname(destination), { recursive: true });
    await writeFile(destination, args.file_text, {
      encoding: "utf8",
      flag: "wx",
    });
  } else if (command === "str_replace")
    await edit(
      { ...args, old_string: args.old_str, new_string: args.new_str ?? "" },
      params,
      context,
    );
  else if (command === "insert") {
    if (!Number.isInteger(args.insert_line) || typeof args.new_str !== "string")
      throw new Error("insert requires insert_line and new_str");
    const text = utf8(await readFile(file)),
      all = text.match(/[^\n]*\n|[^\n]+$/g) || [],
      index = Number(args.insert_line);
    if (index < 0 || index > all.length)
      throw new Error(`insert_line out of range: ${index}`);
    all.splice(
      index,
      0,
      args.new_str.endsWith("\n") ? args.new_str : args.new_str + "\n",
    );
    await write({ ...args, content: all.join("") }, params, context);
  } else throw new Error(`unknown command: ${command}`);
  return ok({ path: file, command });
}
export const handlers: Record<
  string,
  (a: JsonObject, p: JsonObject, c: CapabilityContext) => Promise<string>
> = { read, write, edit, list_dir, glob, grep, read_image, str_replace_editor };
export async function dispatch(
  name: string,
  args: JsonObject,
  params: JsonObject = {},
  context: CapabilityContext = {},
): Promise<string> {
  try {
    const fn = handlers[name];
    if (!fn) throw new Error(`unknown tool: ${name}`);
    return await fn(args, params, context);
  } catch (error) {
    return failure(error);
  }
}
