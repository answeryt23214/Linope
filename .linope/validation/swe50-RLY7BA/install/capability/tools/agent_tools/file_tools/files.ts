import {
  read,
  write,
  edit as harnessEdit,
  apply_patch,
  grep,
  find,
  read_image,
  str_replace_editor,
} from "./harness.js";
import {
  DependencyUnavailable,
  failure,
  ok,
  type CapabilityContext,
  type JsonObject,
} from "../../../types.js";

export { read, write, grep };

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
    context.cwd || undefined,
  );
}
export function lines(text: string): string[] {
  if (!text) return [];
  const result = text.split(/\r\n|\n|\r/);
  if (result.at(-1) === "") result.pop();
  return result;
}
const utf8 = (data: Uint8Array) =>
  new TextDecoder("utf-8", { fatal: true }).decode(data);
// Literal replacement for the separate file_ops patch contract.
export async function edit(
  args: JsonObject,
  _params: JsonObject,
  context: CapabilityContext,
) {
  if (typeof args.old_string !== "string" || !args.old_string)
    throw new Error("old_string must be non-empty");
  if (typeof args.new_string !== "string")
    throw new Error("new_string must be a string");
  const access = fileAccess(context);
  const file = String(args.file_path ?? args.path ?? "");
  const text = utf8(await access.read(file));
  const parts = text.split(args.old_string);
  const count = parts.length - 1;
  if (!count) throw new Error("old_string not found");
  if (!args.replace_all && count !== 1)
    throw new Error(`old_string must appear exactly once (found ${count})`);
  context.signal?.throwIfAborted();
  await access.write(file, parts.join(args.new_string));
  return ok({ path: file, replacements: count });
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
export const handlers: Record<
  string,
  (a: JsonObject, p: JsonObject, c: CapabilityContext) => Promise<string>
> = {
  read,
  write,
  edit: harnessEdit,
  apply_patch,
  find,
  grep,
  read_image,
  str_replace_editor,
};
// Each plugin process holds one queue per canonical file, without sharing grants.
const writes = new Map<string, Promise<unknown>>();
export async function locked<T>(
  file: string,
  fn: () => Promise<T>,
): Promise<T> {
  if (process.platform === "win32") file = file.toLowerCase();
  const previous = writes.get(file) || Promise.resolve();
  const current = previous.catch(() => {}).then(fn);
  writes.set(file, current);
  try {
    return await current;
  } finally {
    if (writes.get(file) === current) writes.delete(file);
  }
}
export async function dispatch(
  name: string,
  args: JsonObject,
  params: JsonObject = {},
  context: CapabilityContext = {},
): Promise<string> {
  try {
    context.signal?.throwIfAborted();
    const fn = handlers[name];
    if (!fn) throw new Error(`unknown tool: ${name}`);
    if (
      name === "edit" ||
      name === "apply_patch" ||
      name === "write" ||
      (name === "str_replace_editor" && args.command !== "view")
    ) {
      const file = await target(
        args.file_path ?? args.path,
        true,
        params,
        context,
      );
      return await locked(file, () => {
        context.signal?.throwIfAborted();
        return fn(args, params, context);
      });
    }
    return await fn(args, params, context);
  } catch (error) {
    return failure(error);
  }
}
