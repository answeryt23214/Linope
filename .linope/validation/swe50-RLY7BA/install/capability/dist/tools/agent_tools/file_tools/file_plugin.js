import path from "node:path";
import { target, lines, write, edit, globRegex, locked } from "./files.js";
import { walk } from "../../../sandbox/access.js";
import { DependencyUnavailable, failure, object, } from "../../../types.js";
export function normalize_read_pagination(offset = 1, limit = 500) {
    return [
        Math.max(1, Math.trunc(offset || 1)),
        Math.min(2000, Math.max(1, Math.trunc(limit || 500))),
    ];
}
export function normalize_search_pagination(offset = 0, limit = 50) {
    return [
        Math.max(0, Math.trunc(offset || 0)),
        Math.min(1000, Math.max(1, Math.trunc(limit || 50))),
    ];
}
export function redact_sensitive_text(text) {
    return text.replace(/\b(api[_-]?key|token|secret|password|authorization)(\s*[:=]\s*)([^\s,;&]+)/gi, (_match, key, separator) => key + separator + "[REDACTED]");
}
export function truncate_to_char_budget(content, max_chars) {
    if (content.length <= max_chars)
        return [content, content ? content.split("\n").length : 0, false];
    const kept = [];
    let used = 0;
    for (const line of content.split("\n")) {
        const addition = line.length + (kept.length ? 1 : 0);
        if (used + addition > max_chars)
            break;
        kept.push(line);
        used += addition;
    }
    if (!kept.length)
        kept.push([...content.split("\n")[0]].slice(0, max_chars).join(""));
    return [kept.join("\n"), kept.length, true];
}
const binary = new Set([
    ".7z",
    ".avi",
    ".bin",
    ".bmp",
    ".dll",
    ".exe",
    ".gif",
    ".gz",
    ".ico",
    ".jar",
    ".jpeg",
    ".jpg",
    ".mov",
    ".mp3",
    ".mp4",
    ".pdf",
    ".png",
    ".so",
    ".tar",
    ".webp",
    ".woff",
    ".woff2",
    ".zip",
]);
/** Per-caller read cache and serialized edits replace task-id globals. */
export class FileTools {
    context;
    params;
    stamps;
    cache;
    constructor(context, params = {}, stamps = new Map(), cache = new Map()) {
        this.context = context;
        this.params = params;
        this.stamps = stamps;
        this.cache = cache;
    }
    async read_file_tool(args) {
        const file = await target(args.path, false, this.params, this.context);
        const info = await this.context.files.stat(file);
        if (info.is_dir)
            throw new Error(`Cannot read non-regular file: ${file}`);
        if (binary.has(path.extname(file).toLowerCase()))
            throw new Error(`Cannot read binary file '${args.path}' (${path.extname(file)}). Use read_image for images, or terminal to inspect binary files.`);
        if (["auth.json", "credentials.json"].includes(path.basename(file).toLowerCase()))
            throw new Error(`Reading sensitive file '${path.basename(file)}' is blocked.`);
        const [offset, limit] = normalize_read_pagination(Number(args.offset), Number(args.limit)), key = JSON.stringify([file, offset, limit]), cached = this.cache.get(key);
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
                content: "[File unchanged since earlier read; refer to the previous result.]",
            };
        }
        const content = new TextDecoder("utf-8", { fatal: true }).decode(await this.context.files.read(file)), all = lines(content), page = all
            .slice(offset - 1, offset - 1 + limit)
            .map((line, i) => `${offset + i}|${line}`)
            .join("\n"), [trimmed, kept, truncated] = truncate_to_char_budget(page, Number(this.params.file_read_max_chars) || 100000);
        this.stamps.set(file, info.mtime_ms);
        this.cache.set(key, { mtime: info.mtime_ms, hits: 0 });
        if (this.cache.size > 256)
            this.cache.delete(this.cache.keys().next().value);
        return {
            content: redact_sensitive_text(trimmed),
            total_lines: all.length,
            file_size: info.size,
            truncated: truncated || offset - 1 + limit < all.length,
            ...(truncated
                ? {
                    truncated_by: "bytes",
                    next_offset: offset + kept,
                    hint: `Use offset=${offset + kept} to continue reading.`,
                }
                : {}),
        };
    }
    async write_file_tool(args) {
        if (typeof args.path !== "string" || !args.path)
            throw new Error("write_file: missing required field 'path'");
        if (typeof args.content !== "string")
            throw new Error("write_file: 'content' must be a string");
        if (/^(?:\s*\d+\|.*\n){2,}/.test(args.content))
            throw new Error("Refusing to write internal read_file display text as file content. Strip read_file line-number prefixes before writing.");
        const file = await target(args.path, true, this.params, this.context);
        return locked(file, async () => {
            this.context.signal?.throwIfAborted();
            const warning = await this.stale(file);
            const result = JSON.parse(await write(args, this.params, this.context));
            if (!result.success)
                throw new Error(result.error);
            await this.invalidate(file);
            return {
                path: file,
                bytes_written: result.bytes,
                resolved_path: file,
                files_modified: [file],
                ...(warning ? { _warning: warning } : {}),
            };
        });
    }
    async patch_tool(args) {
        if (args.mode === "patch")
            return { error: "V4A patches are unavailable in standalone mode." };
        if (args.mode && args.mode !== "replace")
            throw new Error(`Unknown mode: ${args.mode}`);
        if (!args.path)
            throw new Error("path required");
        const file = await target(args.path, true, this.params, this.context);
        return locked(file, async () => {
            this.context.signal?.throwIfAborted();
            const warning = await this.stale(file);
            const result = JSON.parse(await edit(args, this.params, this.context));
            if (!result.success)
                return {
                    error: result.error,
                    _hint: "old_string not found. Use read_file to verify the current content, or search_files to locate the text.",
                };
            await this.invalidate(file);
            return {
                path: file,
                replacements: result.replacements,
                resolved_path: file,
                files_modified: [file],
                ...(warning ? { _warning: warning } : {}),
            };
        });
    }
    async stale(file) {
        const stamp = this.stamps.get(file);
        try {
            if (stamp !== undefined &&
                stamp !== (await this.context.files.stat(file)).mtime_ms)
                return `Warning: ${file} was modified since you last read it (external edit or concurrent agent). The content you read may be stale. Consider re-reading the file to verify before writing.`;
        }
        catch {
            /* new file */
        }
        return "";
    }
    async invalidate(file) {
        for (const key of this.cache.keys())
            if (JSON.parse(key)[0] === file)
                this.cache.delete(key);
        this.stamps.set(file, (await this.context.files.stat(file)).mtime_ms);
    }
    async search_tool(args) {
        if (!this.context.files)
            throw new DependencyUnavailable("files.resolve");
        const root = await target(args.path, false, this.params, this.context), info = await this.context.files.stat(root), files = !info.is_dir
            ? (async function* () {
                yield root;
            })()
            : walk(root, this.context.files), regex = new RegExp(String(args.pattern || "")), filter = args.file_glob ? globRegex(String(args.file_glob)) : null, [offset, limit] = normalize_search_pagination(Number(args.offset), Number(args.limit)), matches = [];
        for await (const file of files) {
            if (filter && !filter.test(path.basename(file)))
                continue;
            if (args.target === "files") {
                if (regex.test(file))
                    matches.push({ path: file });
                continue;
            }
            let content;
            try {
                content = new TextDecoder("utf-8", { fatal: true }).decode(await this.context.files.read(file));
            }
            catch (error) {
                if (error.code ===
                    "ERR_ENCODING_INVALID_ENCODED_DATA")
                    continue;
                throw error;
            }
            for (const [i, line] of lines(content).entries())
                if (regex.test(line))
                    matches.push({
                        path: file,
                        line: i + 1,
                        content: redact_sensitive_text(line),
                    });
        }
        return {
            matches: matches.slice(offset, offset + limit),
            total_count: matches.length,
            truncated: offset + limit < matches.length,
        };
    }
    async load(kind, body, params = this.params, context = this.context) {
        // Only stamps, read history and locks survive a request, never its grant.
        if (context !== this.context)
            return new FileTools(context, params, this.stamps, this.cache).load(kind, body);
        if (kind !== "tool")
            throw new Error(`Unsupported resource kind: ${kind}`);
        try {
            const row = object(body), args = object(row.arguments ?? row), name = String(row.name || "");
            const result = name === "read_file"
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
        }
        catch (error) {
            return failure(error);
        }
    }
}
export const create = (context, params = {}) => new FileTools(context, params);
export const load = (kind, body, params = {}, context = {}) => new FileTools(context, params).load(kind, body);
export const PLUGIN_NAME = "file_ops";
export const PLUGIN_VERSION = "1.0";
