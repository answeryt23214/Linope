import path from "node:path";
import { truncateWithoutSplittingSurrogatePair } from "@deepseek-ai/dsh-output-retention";
import { access, withWriteLock } from "../harness.js";
import { readWindow } from "./read_plugin.js";
import { writeUnlocked } from "./write_plugin.js";
import { mutateUnlocked } from "./edit_plugin.js";
import { grepSearch } from "./grep_plugin.js";
import { globSearch } from "./find_plugin.js";
import {
  failure,
  object,
  type CapabilityContext,
  type JsonObject,
} from "../../../types.js";

export function normalize_read_pagination(
  offset = 1,
  limit = 500,
): [number, number] {
  return [
    Math.max(1, Math.trunc(offset || 1)),
    Math.min(2000, Math.max(1, Math.trunc(limit || 500))),
  ];
}
export function normalize_search_pagination(
  offset = 0,
  limit = 50,
): [number, number] {
  return [
    Math.max(0, Math.trunc(offset || 0)),
    Math.min(1000, Math.max(1, Math.trunc(limit || 50))),
  ];
}
export function redact_sensitive_text(text: string): string {
  return text.replace(
    /\b(api[_-]?key|token|secret|password|authorization)(\s*[:=]\s*)([^\s,;&]+)/gi,
    (_match, key, separator) => key + separator + "[REDACTED]",
  );
}
export function truncate_to_char_budget(
  content: string,
  max_chars: number,
): [string, number, boolean] {
  if (content.length <= max_chars)
    return [content, content ? content.split("\n").length : 0, false];
  const head = truncateWithoutSplittingSurrogatePair(content, max_chars);
  // Preserve complete numbered lines for next_offset unless the first is too long.
  const lastBreak = head.lastIndexOf("\n");
  const page =
    lastBreak < 0 || content[head.length] === "\n"
      ? head
      : head.slice(0, lastBreak);
  return [page, page.split("\n").length, true];
}
/** One file_ops instance shares read history, not the grants used by DSH. */
export class FileTools {
  constructor(
    readonly context: CapabilityContext,
    readonly params: JsonObject = {},
    private stamps = new Map<string, number>(),
    private cache = new Map<string, { mtime: number; hits: number }>(),
  ) {}
  async read_file_tool(args: JsonObject): Promise<JsonObject> {
    const file = await access(this.context).resolve(
      String(args.path || "."),
      false,
      this.context.cwd,
    );
    const info = await this.context.files!.stat(file);
    if (info.is_dir) throw new Error(`Cannot read non-regular file: ${file}`);
    if (
      ["auth.json", "credentials.json"].includes(
        path.basename(file).toLowerCase(),
      )
    )
      throw new Error(
        `Reading sensitive file '${path.basename(file)}' is blocked.`,
      );
    const [offset, limit] = normalize_read_pagination(
        Number(args.offset),
        Number(args.limit),
      ),
      key = JSON.stringify([file, offset, limit]),
      cached = this.cache.get(key);
    if (cached && cached.mtime === info.mtime_ms) {
      cached.hits++;
      if (cached.hits >= 2)
        return {
          error: `BLOCKED: You have called read_file on this exact region ${cached.hits + 1} times and the file has NOT changed. STOP calling read_file for this path.`,
        };
      return {
        unchanged: true,
        path: file,
        offset,
        limit,
        content:
          "[File unchanged since earlier read; refer to the previous result.]",
      };
    }
    const window = await readWindow(
      { file_path: file, offset, limit },
      this.context,
    );
    const page = window.lines
      .map(({ number, text }) => `${number}|${text}`)
      .join("\n");
    const [trimmed, kept, clipped] = truncate_to_char_budget(
      redact_sensitive_text(page),
      Number(this.params.file_read_max_chars) || 100000,
    );
    const truncated = clipped || offset + kept <= window.totalLines;
    this.stamps.set(file, info.mtime_ms);
    this.cache.set(key, { mtime: info.mtime_ms, hits: 0 });
    if (this.cache.size > 256)
      this.cache.delete(this.cache.keys().next().value!);
    return {
      content: trimmed,
      total_lines: window.totalLines,
      file_size: info.size,
      truncated,
      ...(truncated
        ? {
            ...(clipped || kept < limit ? { truncated_by: "bytes" } : {}),
            next_offset: offset + kept,
            hint: `Use offset=${offset + kept} to continue reading.`,
          }
        : {}),
    };
  }
  async write_file_tool(args: JsonObject): Promise<JsonObject> {
    if (typeof args.path !== "string" || !args.path)
      throw new Error("write_file: missing required field 'path'");
    if (typeof args.content !== "string")
      throw new Error("write_file: 'content' must be a string");
    if (/^(?:\s*\d+\|.*\n){2,}/.test(args.content))
      throw new Error(
        "Refusing to write internal read_file display text as file content. Strip read_file line-number prefixes before writing.",
      );
    return this.modify(args.path, async (file) => {
      const result = await writeUnlocked(
        { file_path: file, content: args.content },
        this.context,
      );
      return { bytes_written: result.bytes };
    });
  }
  async patch_tool(args: JsonObject): Promise<JsonObject> {
    const mode = args.mode ?? "replace";
    if (mode !== "replace" && mode !== "patch")
      throw new Error(`Unknown mode: ${args.mode}`);
    // The kernel grants the explicit path, never a path inferred from patch text.
    if (typeof args.path !== "string" || !args.path.trim())
      throw new Error("patch requires path");
    return this.modify(args.path, async (file) => {
      const result = await mutateUnlocked(
        mode === "patch" ? "apply_patch" : "edit",
        mode === "patch"
          ? { file_path: file, input: args.patch }
          : {
              file_path: file,
              old_string: args.old_string,
              new_string: args.new_string,
              replace_all: args.replace_all ?? false,
            },
        this.context,
      );
      return mode === "patch"
        ? { operation: result.operation, bytes_written: result.bytes }
        : { replacements: result.replacements };
    });
  }
  private modify(name: string, run: (file: string) => Promise<JsonObject>) {
    return withWriteLock(this.context, name, async (file) => {
      const warning = await this.stale(file);
      const result = await run(file);
      await this.invalidate(file);
      return {
        ...result,
        path: file,
        resolved_path: file,
        files_modified: [file],
        ...(warning ? { _warning: warning } : {}),
      };
    });
  }
  private async stale(file: string) {
    const stamp = this.stamps.get(file);
    try {
      if (
        stamp !== undefined &&
        stamp !== (await this.context.files!.stat(file)).mtime_ms
      )
        return `Warning: ${file} was modified since you last read it (external edit or concurrent agent). The content you read may be stale. Consider re-reading the file to verify before writing.`;
    } catch {
      /* new file */
    }
    return "";
  }
  private async invalidate(file: string) {
    for (const key of this.cache.keys())
      if (JSON.parse(key)[0] === file) this.cache.delete(key);
    this.stamps.set(file, (await this.context.files!.stat(file)).mtime_ms);
  }
  async search_tool(args: JsonObject): Promise<JsonObject> {
    const workspace = access(this.context);
    const [offset, limit] = normalize_search_pagination(
      Number(args.offset),
      Number(args.limit),
    );
    const page = <T>(
      rows: T[],
      format: (row: T) => JsonObject,
      incomplete?: string,
    ) => ({
      matches: rows.slice(offset, offset + limit).map(format),
      total_count: rows.length,
      truncated: offset + limit < rows.length,
      ...(incomplete ? { incomplete: redact_sensitive_text(incomplete) } : {}),
    });
    if (args.target === "files") {
      const { base, paths, incomplete } = await globSearch(
        args,
        this.context,
        true,
      );
      return page(
        paths,
        (name) => ({ path: path.resolve(base, name) }),
        incomplete,
      );
    }
    if (args.target !== undefined && args.target !== "content")
      throw new Error("search_files target must be content or files");
    const { matches, incomplete } = await grepSearch(
      {
        pattern: args.pattern,
        path: args.path,
        ...(args.file_glob ? { include: args.file_glob } : {}),
      },
      this.context,
    );
    const absolute = (name: string) => path.resolve(workspace.policy.cwd, name);
    if (args.output_mode === "files_only" || args.output_mode === "count") {
      const counts = new Map<string, number>();
      for (const row of matches)
        counts.set(row.path, (counts.get(row.path) ?? 0) + 1);
      return page(
        [...counts],
        ([name, count]) => ({
          path: absolute(name),
          ...(args.output_mode === "count" ? { count } : {}),
        }),
        incomplete,
      );
    }
    return page(
      matches,
      (row) => ({
        path: absolute(row.path),
        line: row.lineNumber,
        content: redact_sensitive_text(row.line),
      }),
      incomplete,
    );
  }
  async load(
    kind: string,
    body: unknown,
    params = this.params,
    context = this.context,
  ): Promise<string> {
    // Only stamps, read history and locks survive a request, never its grant.
    if (context !== this.context)
      return new FileTools(context, params, this.stamps, this.cache).load(
        kind,
        body,
      );
    if (kind !== "tool") throw new Error(`Unsupported resource kind: ${kind}`);
    try {
      context.signal?.throwIfAborted();
      const row = object(body),
        args = object(row.arguments ?? row),
        name = String(row.name || "");
      const result =
        name === "read_file"
          ? await this.read_file_tool(args)
          : name === "write_file"
            ? await this.write_file_tool(args)
            : name === "patch"
              ? await this.patch_tool(args)
              : name === "search_files"
                ? await this.search_tool(args)
                : (() => {
                    throw new Error(`unknown tool: ${name}`);
                  })();
      return JSON.stringify(result);
    } catch (error) {
      return failure(error);
    }
  }
}
export const create = (context: CapabilityContext, params: JsonObject = {}) =>
  new FileTools(context, params);
export const load = (
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
) => new FileTools(context, params).load(kind, body);

export const PLUGIN_NAME = "file_ops";

export const PLUGIN_VERSION = "1.0";
