import { readFile, writeFile, mkdir, stat, readdir } from "node:fs/promises";
import path from "node:path";
import { walk } from "../../../sandbox/access.js";
import { DependencyUnavailable, failure, ok, } from "../../../types.js";
function fileAccess(context) {
    if (!context.files)
        throw new DependencyUnavailable("files.resolve");
    return context.files;
}
export async function target(value, write, params, context) {
    return fileAccess(context).resolve(String(value || "."), write, String(params.workspace || context.cwd || process.cwd()));
}
export function lines(text) {
    if (!text)
        return [];
    const result = text.split(/\r\n|\n|\r/);
    if (result.at(-1) === "")
        result.pop();
    return result;
}
const numbered = (text, start) => text.map((line, i) => `${String(start + i).padStart(6)}|${line}`).join("\n");
const utf8 = (data) => new TextDecoder("utf-8", { fatal: true }).decode(data);
export async function read(args, params, context) {
    const access = fileAccess(context);
    const requested = String(args.file_path ?? args.path ?? "");
    let file = requested;
    let all;
    if (access.read) {
        const data = await access.read(requested, String(params.workspace || context.cwd || ""));
        all = lines(typeof data === "string" ? data : utf8(data));
    }
    else {
        file = await target(requested, false, params, context);
        all = lines(utf8(await readFile(file)));
    }
    const start = Math.trunc(Number(args.offset ?? 1)), limit = Math.trunc(Number(args.limit ?? 2000));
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
export async function write(args, params, context) {
    if (typeof args.content !== "string")
        throw new TypeError("content must be a string");
    const access = fileAccess(context);
    const requested = String(args.file_path ?? args.path ?? "");
    if (access.write) {
        await access.write(requested, args.content, String(params.workspace || context.cwd || ""));
        return ok({ path: requested, bytes: Buffer.byteLength(args.content) });
    }
    const file = await target(requested, true, params, context);
    await mkdir(path.dirname(file), { recursive: true });
    await writeFile(file, args.content, "utf8");
    return ok({ path: file, bytes: Buffer.byteLength(args.content) });
}
export async function edit(args, params, context) {
    const file = await target(args.file_path ?? args.path, false, params, context), text = utf8(await readFile(file));
    if (typeof args.old_string !== "string" || !args.old_string)
        throw new Error("old_string must be non-empty");
    if (typeof args.new_string !== "string")
        throw new Error("new_string must be a string");
    const count = text.split(args.old_string).length - 1;
    if (!count)
        throw new Error("old_string not found");
    if (!args.replace_all && count !== 1)
        throw new Error(`old_string must appear exactly once (found ${count})`);
    const destination = await target(file, true, params, context);
    await writeFile(destination, args.replace_all
        ? text.split(args.old_string).join(args.new_string)
        : text.replace(args.old_string, () => String(args.new_string)));
    return ok({ path: file, replacements: args.replace_all ? count : 1 });
}
export async function list_dir(args, params, context) {
    if (context.files?.list) {
        const root = String(args.path || ".");
        const names = await context.files.list(root);
        return ok({ path: root, entries: names.map((name) => ({ name })) });
    }
    const root = await target(args.path, false, params, context), entries = [];
    for (const entry of await readdir(root, { withFileTypes: true })) {
        try {
            await fileAccess(context).resolve(path.join(root, entry.name), false);
            entries.push({
                name: entry.name,
                kind: entry.isDirectory() ? "dir" : "file",
            });
        }
        catch {
            /* blocked child */
        }
    }
    entries.sort((a, b) => (a.kind === b.kind ? 0 : a.kind === "dir" ? -1 : 1) ||
        a.name.toLowerCase().localeCompare(b.name.toLowerCase()));
    return ok({ path: root, entries });
}
export function globRegex(pattern) {
    let source = "";
    for (let i = 0; i < pattern.length; i++) {
        const c = pattern[i];
        if (c === "*") {
            if (pattern[i + 1] === "*") {
                i++;
                if (pattern[i + 1] === "/") {
                    i++;
                    source += "(?:.*/)?";
                }
                else
                    source += ".*";
            }
            else
                source += "[^/]*";
        }
        else if (c === "?")
            source += "[^/]";
        else
            source += c.replace(/[\\^$.*+?()[\]{}|]/g, "\\$&");
    }
    return new RegExp(`^${source}$`);
}
// Keep a bounded number of workspace requests in flight. Directory batches
// are consumed in order so results do not depend on RPC completion order.
const searchBatch = 12;
async function* searchFiles(root, context, directory = true, preview) {
    const files = fileAccess(context);
    context.signal?.throwIfAborted();
    if (!directory) {
        yield [{ file: root, time: 0 }];
        return;
    }
    if (!files.list || !files.stat) {
        for await (const file of walk(root, files))
            yield [{ file, time: (await stat(file)).mtimeMs }];
        return;
    }
    const seen = new Set();
    const pending = [root];
    while (pending.length) {
        context.signal?.throwIfAborted();
        const batch = pending.splice(-searchBatch);
        const entries = await Promise.all(batch.map(async (file) => {
            // For likely text files, a successful authorized read already proves
            // this is a file. A directory can also have an extension, so confirm
            // its type on failure before descending or reporting a read error.
            if (preview && file !== root && path.extname(file)) {
                try {
                    const text = await preview(file);
                    if (text !== undefined)
                        return { file, text };
                }
                catch (error) {
                    context.signal?.throwIfAborted();
                    const meta = await files.stat(file, undefined, "search");
                    if (!meta.is_dir)
                        throw error;
                    return { file, meta };
                }
            }
            return { file, meta: await files.stat(file, undefined, "search") };
        }));
        const found = [];
        const dirs = [];
        for (const { file, meta, text } of entries) {
            if (!meta) {
                if (text !== null)
                    found.push({ file, time: 0, text });
                continue;
            }
            if (!meta.is_dir) {
                found.push({ file, time: Number(meta.mtime_ms ?? 0) });
                continue;
            }
            const identity = String(meta.path ?? file);
            if (seen.has(identity))
                continue;
            seen.add(identity);
            dirs.push(file);
        }
        context.signal?.throwIfAborted();
        if (found.length)
            yield found;
        const children = await Promise.all(dirs.map(async (dir) => {
            context.signal?.throwIfAborted();
            const names = await files.list(dir, undefined, "search");
            return names
                .filter((name) => ![".git", ".hg", ".svn", ".linope"].includes(name))
                .map((name) => path.join(dir, name));
        }));
        for (const paths of children)
            for (const child of paths)
                pending.push(child);
    }
}
export async function glob(args, params, context) {
    const pattern = String(args.pattern || "").replaceAll("\\", "/");
    if (!pattern.trim())
        throw new Error("invalid pattern: expected a non-empty string");
    const filesApi = fileAccess(context);
    const root = filesApi.list && filesApi.stat
        ? String(args.path || ".")
        : await target(args.path, false, params, context), regex = globRegex(pattern.includes("/") ? pattern : `**/${pattern}`), found = [];
    for await (const batch of searchFiles(root, context))
        for (const { file, time } of batch) {
            const rel = path.relative(root, file).replaceAll("\\", "/");
            if (regex.test(rel))
                found.push({ file: rel, time });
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
export async function grep(args, params, context) {
    if (!String(args.pattern || "").trim())
        throw new Error("invalid pattern: expected a non-empty string");
    const files = fileAccess(context);
    context.signal?.throwIfAborted();
    const managed = files.list && files.stat;
    if (managed && !files.read)
        throw new DependencyUnavailable("files.read");
    const regex = new RegExp(String(args.pattern)), root = managed
        ? String(args.path || ".")
        : await target(args.path, false, params, context), directory = managed
        ? Boolean((await files.stat(root, undefined, "search")).is_dir)
        : (await stat(root)).isDirectory();
    const include = args.include
        ? globRegex(String(args.include).replaceAll("\\", "/"))
        : null;
    const groups = Object.create(null);
    let count = 0;
    const readText = async (file) => {
        context.signal?.throwIfAborted();
        try {
            const data = managed
                ? await files.read(file, undefined, "search")
                : await readFile(file);
            return typeof data === "string" ? data : utf8(data);
        }
        catch (error) {
            context.signal?.throwIfAborted();
            // Search text files only. A denied read or timeout must not look like
            // a successful search with zero matches.
            if (directory &&
                error instanceof Error &&
                (/stream did not contain valid UTF-8/i.test(error.message) ||
                    error.code ===
                        "ERR_ENCODING_INVALID_ENCODED_DATA"))
                return null;
            throw error;
        }
    };
    const relative = (file) => path
        .relative(directory ? root : path.dirname(root), file)
        .replaceAll("\\", "/");
    const byPath = /[/\\]/.test(String(args.include));
    const matches = (file) => !include || include.test(byPath ? relative(file) : path.basename(file));
    const preview = async (file) => matches(file) ? readText(file) : undefined;
    outer: for await (const batch of searchFiles(root, context, directory, preview)) {
        const candidates = batch.filter(({ file }) => matches(file));
        const texts = await Promise.all(candidates.map(({ file, text }) => text === undefined ? readText(file) : text));
        context.signal?.throwIfAborted();
        for (const [index, content] of texts.entries()) {
            if (content === null)
                continue;
            const rel = relative(candidates[index].file);
            for (const [i, line] of lines(content).entries())
                if (regex.test(line)) {
                    (groups[rel] ??= []).push({ line: i + 1, text: line });
                    if (++count >= 100)
                        break outer;
                }
        }
    }
    return ok({ path: root, matches: groups, count, truncated: count >= 100 });
}
export async function read_image(args, params, context) {
    const file = await target(args.file_path ?? args.path, false, params, context), suffix = path.extname(file).toLowerCase(), types = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
    };
    if (!types[suffix])
        throw new Error(`unsupported image type: ${suffix}`);
    const data = await readFile(file);
    return ok({
        path: file,
        mediaType: types[suffix],
        bytes: data.length,
        ...(args.data === true ? { data: data.toString("base64") } : {}),
    });
}
export async function str_replace_editor(args, params, context) {
    const file = await target(args.path, false, params, context), command = String(args.command);
    if (command === "view") {
        if ((await stat(file)).isDirectory()) {
            const listing = [];
            for (const entry of (await readdir(file, { withFileTypes: true })).sort((a, b) => a.name.localeCompare(b.name))) {
                if (entry.name.startsWith("."))
                    continue;
                try {
                    const child = await target(path.join(file, entry.name), false, params, context);
                    listing.push(entry.name + (entry.isDirectory() ? "/" : ""));
                    if (entry.isDirectory())
                        for (const nested of await readdir(child, {
                            withFileTypes: true,
                        })) {
                            if (!nested.name.startsWith(".")) {
                                await target(path.join(child, nested.name), false, params, context);
                                listing.push(`  ${nested.name}${nested.isDirectory() ? "/" : ""}`);
                            }
                        }
                }
                catch {
                    /* blocked */
                }
            }
            return ok({ path: file, listing });
        }
        const all = lines(utf8(await readFile(file))), range = args.view_range;
        if (range && range.length !== 2)
            throw new Error("view_range must be [start, end]");
        const start = Math.max(range?.[0] ?? 1, 1), end = range?.[1] === -1 ? all.length : (range?.[1] ?? all.length);
        const content = numbered(all.slice(start - 1, end), start);
        return ok({
            path: file,
            content: content.length > 16000
                ? content.slice(0, 16000) + "<response clipped>"
                : content,
        });
    }
    if (command === "create") {
        try {
            await stat(file);
            throw new Error(`create refused: file already exists: ${file}`);
        }
        catch (error) {
            if (error.code !== "ENOENT")
                throw error;
        }
        if (typeof args.file_text !== "string")
            throw new Error("create requires file_text");
        const destination = await target(args.path, true, params, context);
        await mkdir(path.dirname(destination), { recursive: true });
        await writeFile(destination, args.file_text, {
            encoding: "utf8",
            flag: "wx",
        });
    }
    else if (command === "str_replace")
        await edit({ ...args, old_string: args.old_str, new_string: args.new_str ?? "" }, params, context);
    else if (command === "insert") {
        if (!Number.isInteger(args.insert_line) || typeof args.new_str !== "string")
            throw new Error("insert requires insert_line and new_str");
        const text = utf8(await readFile(file)), all = text.match(/[^\n]*\n|[^\n]+$/g) || [], index = Number(args.insert_line);
        if (index < 0 || index > all.length)
            throw new Error(`insert_line out of range: ${index}`);
        all.splice(index, 0, args.new_str.endsWith("\n") ? args.new_str : args.new_str + "\n");
        await write({ ...args, content: all.join("") }, params, context);
    }
    else
        throw new Error(`unknown command: ${command}`);
    return ok({ path: file, command });
}
export const handlers = { read, write, edit, list_dir, glob, grep, read_image, str_replace_editor };
export async function dispatch(name, args, params = {}, context = {}) {
    try {
        const fn = handlers[name];
        if (!fn)
            throw new Error(`unknown tool: ${name}`);
        return await fn(args, params, context);
    }
    catch (error) {
        return failure(error);
    }
}
