// Adapted from DeepSeek Harness 0.3.0-rc.4 (MIT). See LICENSE.deepseek.
import { execFile } from "node:child_process";
import { pipeline } from "node:stream/promises";
import path from "node:path";
import { walk, type SandboxFileAccess } from "../../../../sandbox/access.js";
import type { JsonObject } from "../../../../types.js";

const maxMatches = 250;
export interface GrepMatch {
  path: string;
  lineNumber: number;
  line: string;
}
export interface GrepInput {
  pattern: string;
  path?: string;
  include?: string;
}
function validateInclude(include: string): void {
  if (include.trim().length === 0)
    throw new Error("include must be a non-empty glob when given");
  if (include.startsWith("!"))
    throw new Error(
      'include must be a positive glob filter; negated patterns ("!…") are not supported',
    );
  let braceDepth = 0;
  for (const char of include) {
    if (char === "{") braceDepth++;
    else if (char === "}") braceDepth = Math.max(0, braceDepth - 1);
    else if (char === "," && braceDepth === 0) {
      throw new Error(
        "include must be one glob, not a comma-separated list (use {a,b} alternation instead)",
      );
    }
  }
}

/**
 * Validate value constraints the schema DSL can't express: a non-EMPTY
 * `pattern` (whitespace is a legitimate regex), a non-blank `path` when given,
 * and a single positive `include` glob ({@link GrepInput}). An exact empty
 * `include` is treated as omitted; whitespace-only values remain invalid.
 * Invalid arguments fail before launching ripgrep.
 *
 * @param args - the schema-validated `grep` arguments.
 * @returns the accepted input with an empty `include` omitted.
 */
export function parseGrepArgs(args: {
  pattern: string;
  path?: string;
  include?: string;
}): GrepInput {
  if (args.pattern.length === 0)
    throw new Error("pattern must be a non-empty string");
  if (args.path !== undefined && args.path.trim().length === 0)
    throw new Error("path must be a non-empty string when given");
  const include = args.include === "" ? undefined : args.include;
  if (include !== undefined) validateInclude(include);
  return {
    pattern: args.pattern,
    ...(args.path !== undefined ? { path: args.path } : {}),
    ...(include !== undefined ? { include } : {}),
  };
}
function malformedRecord(detail: string, cause?: unknown): Error {
  return new Error(
    `grep received malformed ripgrep --json output (${detail})`,
    cause !== undefined ? { cause } : undefined,
  );
}

/**
 * Parse one `rg --json` NDJSON line into a match, `undefined` for the
 * non-match record types (`begin`/`end`/`context`/`summary`). A line that is
 * not JSON, or a `match` record missing its path / line number / line content,
 * throws {@link SearchError} `SEARCH_FAILED`. A match whose line is not valid
 * UTF-8 (ripgrep sends base64 `bytes` instead of `text`) yields a placeholder
 * preview rather than failing the whole search.
 */
function parseRecord(line: string): GrepMatch | undefined {
  let parsed: unknown;
  try {
    parsed = JSON.parse(line);
  } catch (error: unknown) {
    throw malformedRecord("a line is not JSON", error);
  }
  if (typeof parsed !== "object" || parsed === null)
    throw malformedRecord("a record is not an object");
  const record = parsed as { type?: unknown; data?: unknown };
  // Non-match record types (begin/end/context/summary — and any future type)
  // are transport framing, not results: skipped, not malformed.
  if (record.type !== "match") return undefined;
  if (typeof record.data !== "object" || record.data === null)
    throw malformedRecord("a match record has no data");
  const data = record.data as {
    path?: unknown;
    line_number?: unknown;
    lines?: unknown;
  };
  const pathText =
    typeof data.path === "object" && data.path !== null
      ? (data.path as { text?: unknown }).text
      : undefined;
  if (typeof pathText !== "string")
    throw malformedRecord("a match record has no path text");
  if (typeof data.line_number !== "number")
    throw malformedRecord("a match record has no line number");
  if (typeof data.lines !== "object" || data.lines === null)
    throw malformedRecord("a match record has no line content");
  const lines = data.lines as { text?: unknown; bytes?: unknown };
  if (typeof lines.text === "string") {
    return {
      path: pathText,
      lineNumber: data.line_number,
      line: lines.text.replace(/\r?\n$/, ""),
    };
  }
  if (typeof lines.bytes === "string") {
    return {
      path: pathText,
      lineNumber: data.line_number,
      line: "(line is not valid UTF-8)",
    };
  }
  throw malformedRecord("a match record has neither line text nor bytes");
}

/**
 * Parse complete `rg --json` stdout into flat matches, in output order (ripgrep
 * emits one file's matches contiguously). Only `match` records are consumed.
 *
 * @param stdout - the complete raw `rg --json` stdout.
 * @returns the flat matches; empty for output with no match records.
 */
export function parseGrepMatches(stdout: string): GrepMatch[] {
  const matches: GrepMatch[] = [];
  for (const line of stdout.split("\n")) {
    if (line.length === 0) continue;
    const match = parseRecord(line);
    if (match !== undefined) matches.push(match);
  }
  return matches;
}

/** `match` / `matches` for a count. */
export function matchNoun(count: number): string {
  return count === 1 ? "match" : "matches";
}

/**
 * Group flat matches by file (first-seen order) into the model-facing body:
 * each file's display path, then one `Line N: <text>` row per match.
 *
 * @param matches - the flat matches to render.
 * @returns the grouped body text.
 */
export function formatGrepMatches(matches: GrepMatch[]): string {
  const byFile = new Map<string, GrepMatch[]>();
  for (const match of matches) {
    const group = byFile.get(match.path);
    if (group !== undefined) group.push(match);
    else byFile.set(match.path, [match]);
  }
  const sections: string[] = [];
  for (const [path, group] of byFile) {
    sections.push(
      `${path}\n${group.map((m) => `Line ${m.lineNumber}: ${m.line}`).join("\n")}`,
    );
  }
  return sections.join("\n\n");
}

// Pass authorized bytes, never a workspace path, to the packaged binary. The
// line index maps each rg match back to the file that contributed that line.
export async function searchWorkspace(
  args: JsonObject,
  files: SandboxFileAccess,
  signal?: AbortSignal,
) {
  signal?.throwIfAborted();
  if (typeof args.pattern !== "string") throw new Error("Expected pattern");
  const input = parseGrepArgs({
    pattern: args.pattern,
    path: String(args.path ?? "."),
    include: args.include === undefined ? undefined : String(args.include),
  });
  const { path: root, is_dir: directory } = await files.stat(input.path!);
  const base = directory ? root : path.dirname(root);
  const include = input.include?.replaceAll("\\", "/");
  const starts: { file: string; first: number }[] = [];
  const read = async (file: string) => {
    const data = await files.read(file);
    if (directory && data.includes(0)) return;
    try {
      const text = new TextDecoder("utf-8", { fatal: true }).decode(data);
      if (text)
        return { file: path.relative(base, file).replaceAll("\\", "/"), text };
    } catch (error) {
      if (!directory || !(error instanceof TypeError)) throw error;
    }
  };
  async function* contents() {
    let first = 1;
    const pending: string[] = [];
    async function* flush() {
      const batch = await Promise.all(pending.splice(0).map(read));
      for (const item of batch) {
        if (!item) continue;
        signal?.throwIfAborted();
        const { file, text } = item;
        starts.push({ file, first });
        const body = text.endsWith("\n") ? text : text + "\n";
        for (let i = body.indexOf("\n"); i >= 0; i = body.indexOf("\n", i + 1))
          first++;
        yield body;
      }
    }
    for await (const file of directory ? walk(root, files) : [root]) {
      signal?.throwIfAborted();
      if (
        include &&
        !path.matchesGlob(
          include.includes("/")
            ? path.relative(base, file)
            : path.basename(file),
          include,
        )
      )
        continue;
      pending.push(file);
      if (pending.length === 16) yield* flush();
    }
    if (pending.length) yield* flush();
  }
  const { rgPath } = await import("@vscode/ripgrep");
  // As in DSH, no shell or config. All model data stays inside one --regexp
  // argument. A single extra match distinguishes a full page from truncation.
  const argv = [
    "--no-config",
    "--json",
    "--text",
    "--max-count=" + (maxMatches + 1),
    "--regexp=" + input.pattern,
    "--",
    "-",
  ];
  let stdin!: NodeJS.WritableStream;
  const output = new Promise<string>((resolve, reject) => {
    const child = execFile(
      rgPath,
      argv,
      {
        windowsHide: true,
        signal,
        encoding: "utf8",
        maxBuffer: 16 * 1024 * 1024,
      },
      (error, stdout, stderr) => {
        if (error && error.code !== 1)
          reject(new Error(stderr.trim() || error.message));
        else resolve(stdout);
      },
    );
    stdin = child.stdin!;
  });
  const [result, feed] = await Promise.allSettled([
    output,
    pipeline(contents(), stdin, { signal }),
  ]);
  signal?.throwIfAborted();
  if (result.status === "rejected") throw result.reason;
  const rows = parseGrepMatches(result.value);
  const truncated = rows.length > maxMatches;
  if (
    feed.status === "rejected" &&
    !(
      truncated &&
      ["EPIPE", "EOF", "ERR_STREAM_PREMATURE_CLOSE"].includes(feed.reason?.code)
    )
  )
    throw feed.reason;
  let current = 0;
  const matches = rows.slice(0, maxMatches).map((row) => {
    while (
      current + 1 < starts.length &&
      starts[current + 1].first <= row.lineNumber
    )
      current++;
    const { file, first } = starts[current];
    return {
      path: file,
      lineNumber: row.lineNumber - first + 1,
      line: row.line.length > 2000 ? row.line.slice(0, 2000) + "…" : row.line,
    };
  });
  return { matches, truncated };
}
