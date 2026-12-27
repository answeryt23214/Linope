// Adapted from DeepSeek Harness 0.3.0-rc.4 (MIT). See LICENSE.deepseek.
export const READ_LIMIT = 2000;
interface ReadInput {
  filePath: string;
  offset: number;
  limit: number;
}

function parsePositiveInteger(value: number, name: string): number {
  if (!Number.isFinite(value) || !Number.isInteger(value) || value < 1) {
    throw new Error(`${name} must be a positive integer`);
  }
  return value;
}

/**
 * Keep Linope's explicit larger windows for process history reads.
 * @param args - the schema-validated raw tool arguments; `offset`/`limit` must be positive integers when given.
 * @returns the validated input with `offset` defaulted to 1 and `limit` to READ_LIMIT.
 */
export function parseReadArgs(args: {
  file_path: string;
  offset?: number;
  limit?: number;
}): ReadInput {
  if (args.file_path.trim().length === 0)
    throw new Error("file_path must be a non-empty string");
  const offset =
    args.offset === undefined ? 1 : parsePositiveInteger(args.offset, "offset");
  const limit =
    args.limit === undefined
      ? READ_LIMIT
      : parsePositiveInteger(args.limit, "limit");
  return { filePath: args.file_path, offset, limit };
}
/** Default maximum characters returned for a single line (the `readMaxLineLength` config). */
export const READ_MAX_LINE_LENGTH = 2000;

/** Default maximum bytes returned for selected file lines (the `readMaxBytes` config). */
export const READ_MAX_BYTES = 50 * 1024;

/** Resolved read window. The consumer applies its defaults/caps before calling. */
export interface ReadWindow {
  /** 1-based first line to return. */
  offset: number;
  /** Maximum number of lines to return. */
  limit: number;
  /** Maximum characters returned for a single line; overflow is truncated with a suffix. */
  maxLineLength: number;
  /** Maximum bytes of selected output; overflow stops the scan and marks `truncatedByBytes`. */
  maxBytes: number;
}

/** One line returned from a text file. */
export interface FileTextLine {
  /** 1-based line number in the file. */
  number: number;
  /** Line text without its trailing newline; from {@link buildWindow}, it references no string larger than one input chunk. */
  text: string;
}

/** The windowed result {@link buildWindow} produces from a file's decoded text. */
export interface WindowResult {
  /** Returned lines, already numbered. */
  lines: FileTextLine[];
  /** Exact total line count in the file. */
  totalLines: number;
  /** Whether selected output hit the byte cap. */
  truncatedByBytes: boolean;
}

interface WindowAccumulator {
  lines: FileTextLine[];
  totalLines: number;
  outputBytes: number;
  truncatedByBytes: boolean;
}

function newAccumulator(): WindowAccumulator {
  return { lines: [], totalLines: 0, outputBytes: 0, truncatedByBytes: false };
}

function truncateLine(line: string, maxLineLength: number): string {
  return line.length > maxLineLength
    ? `${line.substring(0, maxLineLength)}... (line truncated to ${maxLineLength} chars)`
    : line;
}

function lineByteSize(line: string, currentLineCount: number): number {
  return Buffer.byteLength(line, "utf8") + (currentLineCount > 0 ? 1 : 0);
}

function wantsNextLine(acc: WindowAccumulator, request: ReadWindow): boolean {
  return (
    !acc.truncatedByBytes &&
    acc.totalLines + 1 >= request.offset &&
    acc.lines.length < request.limit
  );
}

function consumeLine(
  acc: WindowAccumulator,
  rawLine: string,
  request: ReadWindow,
): void {
  const wanted = wantsNextLine(acc, request);
  acc.totalLines += 1;
  if (!wanted) return;

  const text = truncateLine(rawLine, request.maxLineLength);
  const bytes = lineByteSize(text, acc.lines.length);
  if (acc.outputBytes + bytes > request.maxBytes) {
    acc.truncatedByBytes = true;
    return;
  }
  acc.outputBytes += bytes;
  acc.lines.push({ number: acc.totalLines, text });
}

function stripCarriageReturn(line: string): string {
  return line.endsWith("\r") ? line.slice(0, -1) : line;
}

function finish(
  acc: WindowAccumulator,
  request: ReadWindow,
  displayPath: string,
): WindowResult {
  if (
    !acc.truncatedByBytes &&
    request.offset > acc.totalLines &&
    !(acc.totalLines === 0 && request.offset === 1)
  ) {
    throw new Error(
      `offset ${request.offset} is out of range for "${displayPath}" (${acc.totalLines} lines)`,
    );
  }
  return {
    lines: acc.lines,
    totalLines: acc.totalLines,
    truncatedByBytes: acc.truncatedByBytes,
  };
}

/**
 * Build one window from streamed or whole-file chunks, enforcing line and byte caps while still
 * scanning to an exact total line count, and throwing `FS_NOT_FOUND` when the requested offset is
 * past EOF.
 * @param chunks - decoded text chunks in file order; chunk boundaries carry no meaning. A kept line
 *   that is a whole chunk is returned as that chunk, so a chunk must not be a substring of a larger string.
 * @param request - the resolved window; the caller has already applied its defaults and caps.
 * @param displayPath - the caller-facing path used in the offset-out-of-range error.
 * @returns the numbered window lines, the total line count seen, and the byte-cap truncation flag.
 */
export async function buildWindow(
  chunks: AsyncIterable<string> | Iterable<string>,
  request: ReadWindow,
  displayPath: string,
): Promise<WindowResult> {
  const acc = newAccumulator();
  // Two chars past the truncation point still prove a line overflows after a trailing `\r` is stripped.
  const lineBufferCap = request.maxLineLength + 2;
  let lineBuffer = "";
  let lineHasText = false;
  let lineHasSlice = false;

  // Only lines the window still wants are collected, up to the truncation point.
  function appendToLineBuffer(chunk: string, start: number, end: number): void {
    const stop = Math.min(end, start + lineBufferCap - lineBuffer.length);
    if (stop <= start || !wantsNextLine(acc, request)) return;
    if (start === 0 && stop === chunk.length) {
      lineBuffer += chunk;
    } else {
      lineBuffer += chunk.slice(start, stop);
      lineHasSlice = true;
    }
  }

  function flushLine(): void {
    // A slice keeps its whole chunk alive, and kept lines outlive the read, so a line built from a
    // slice is copied once; a UTF-16LE round trip keeps lone surrogates.
    const line = lineHasSlice
      ? Buffer.from(lineBuffer, "utf16le").toString("utf16le")
      : lineBuffer;
    consumeLine(acc, stripCarriageReturn(line), request);
    lineBuffer = "";
    lineHasSlice = false;
  }

  for await (const chunk of chunks) {
    let startPos = 0;
    let newlinePos: number;
    while ((newlinePos = chunk.indexOf("\n", startPos)) !== -1) {
      appendToLineBuffer(chunk, startPos, newlinePos);
      flushLine();
      lineHasText = false;
      startPos = newlinePos + 1;
    }
    appendToLineBuffer(chunk, startPos, chunk.length);
    if (startPos < chunk.length) lineHasText = true;
  }
  if (lineHasText) flushLine();
  return finish(acc, request, displayPath);
}
