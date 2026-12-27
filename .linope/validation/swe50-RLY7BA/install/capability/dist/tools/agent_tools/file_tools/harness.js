import { mkdir, mkdtemp, readFile, rm, writeFile, utimes, } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { inside, walk } from "../../../sandbox/access.js";
import { DependencyUnavailable, ok, } from "../../../types.js";
import { invoke, subprocess } from "../harness.js";
function access(context) {
    if (!context.files)
        throw new DependencyUnavailable("files.read");
    return context.files;
}
async function staged(fn) {
    const dir = await mkdtemp(path.join(tmpdir(), "linope-dsh-"));
    try {
        return await fn(dir);
    }
    finally {
        await rm(dir, { recursive: true, force: true, maxRetries: 3 });
    }
}
// DSH supplies the tool semantics. Every operation on the actual workspace
// goes through the current invocation's grant, including directory listings.
async function grantedFs(context) {
    const files = access(context);
    const { fileOperations } = await import("@deepseek-ai/dsh-util-file-operations");
    // DSH keys are local to this request. SandboxFileAccess rechecks the path
    // and the corresponding operation on every actual read, write or listing.
    const run = async (request) => {
        if (request.op === "resolve")
            return { display: request.path, real: request.path };
        if (request.op !== "list")
            throw new Error("Expected a directory listing");
        return (await files.list(request.path)).map((entry) => {
            const child = path.join(request.path, entry.name);
            return {
                name: entry.name,
                display: child,
                real: child,
                info: { type: entry.isDirectory() ? "directory" : "file" },
            };
        });
    };
    const { resolve, processPath, listDir } = fileOperations(run, {
        cwd: files.policy.cwd,
        keyOf: (name) => name,
        pathOf: (t) => t.targetKey,
        basisMaxBytes: 0,
    });
    let original;
    return {
        resolve,
        processPath,
        listDir,
        async stat(t) {
            try {
                const info = await files.stat(t.targetKey);
                return {
                    type: info.is_dir ? "directory" : "file",
                    size: info.size,
                    version: String(info.mtime_ms),
                };
            }
            catch (error) {
                if (error.code === "ENOENT")
                    return undefined;
                throw error;
            }
        },
        async readText(t) {
            original = await files.read(t.targetKey);
            return new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(original);
        },
        async writeText(t, content, intent) {
            if (typeof content !== "string")
                throw new TypeError("content must be a string");
            const create = intent?.kind === "createIfAbsent";
            if (intent?.kind === "replaceIfVersion" &&
                (!original || !original.equals(await files.read(t.targetKey))))
                throw new Error("File changed during edit. Read it again.");
            context.signal?.throwIfAborted();
            await files.write(t.targetKey, content, undefined, create);
            return {
                operation: create ? "create" : "update",
                before: null,
                after: content,
            };
        },
    };
}
export async function write(args, _params, context) {
    const file_path = String(args.file_path ?? args.path ?? "");
    if (typeof args.content !== "string")
        throw new TypeError("content must be a string");
    const tool = await import("@deepseek-ai/dsh-tool-fs");
    const { value } = await invoke("write", { file_path, content: args.content }, context.signal, access(context).policy.cwd, { fs: await grantedFs(context) }, (ctx) => tool.apply(ctx, tool.Config({
        read: false,
        write: true,
        edit: false,
        readImage: false,
    })));
    return ok({ path: value.path, bytes: Buffer.byteLength(args.content) });
}
export async function str_replace_editor(args, _params, context) {
    const files = access(context);
    if (typeof args.path !== "string" || !args.path.trim())
        throw new Error("path is required");
    if (!["view", "insert", "create", "str_replace"].includes(String(args.command)))
        throw new Error("Unknown editor command");
    for (const field of ["old_str", "new_str", "file_text"]) {
        if (args[field] != null && typeof args[field] !== "string")
            throw new TypeError(field + " must be a string");
    }
    const file = await files.resolve(args.path, args.command !== "view");
    const tool = await import("@deepseek-ai/dsh-tool-str-replace-editor");
    const { value } = await invoke("str_replace_editor", { ...args, path: file }, context.signal, files.policy.cwd, { fs: await grantedFs(context) }, (ctx) => tool.apply(ctx, tool.Config({})));
    return ok({ path: file, command: args.command, content: value });
}
export async function read_image(args, _params, context) {
    const files = access(context);
    const file_path = String(args.file_path ?? args.path ?? "");
    const file = await files.resolve(file_path);
    const [tool, { LocalAttachmentStore, prepareImageFile }] = await Promise.all([
        import("@deepseek-ai/dsh-tool-fs"),
        import("@deepseek-ai/dsh-attachment-local"),
    ]);
    // The read-only grant has no stat right. Inspect the very same bytes DSH consumes.
    const data = await files.read(file);
    const fs = {
        resolve: () => ({ targetKey: file, displayPath: file }),
        stat: () => ({ type: "file", size: data.length }),
        processPath: () => file,
        readBytes(_target, _signal, limit) {
            if (data.length > limit)
                throw new Error("Image exceeds DSH byte limit");
            return data;
        },
    };
    // This route delivers a normalized image to Linope (desktop or model transport).
    const route = { provider: "linope", model: "image_url" };
    const llm = { resolveModelInfo: () => ({ inputModalities: ["image"] }) };
    // The caller consumes this attachment immediately. DSH validates and
    // normalizes it in memory without creating a second persistent store.
    let imageBytes;
    class InlineAttachment extends LocalAttachmentStore {
        async saveImage(input) {
            const prepared = await prepareImageFile(input, this.imageLimits, this.normalizationPolicy);
            imageBytes = prepared.data;
            return prepared.ref;
        }
    }
    const { value } = await invoke("read_image", { file_path }, context.signal, files.policy.cwd, { fs, llm }, (ctx) => {
        const attachments = new InlineAttachment(ctx, { dshHome: tmpdir() });
        ctx.set("attachments", attachments);
        tool.apply(ctx, tool.Config({
            read: false,
            write: false,
            edit: false,
            readImage: true,
        }));
    }, { session: { requestHeader: () => ({ config: route }) } });
    if (!imageBytes)
        throw new Error("Missing image attachment");
    context.signal?.throwIfAborted();
    const { mediaType, bytes, width, height } = value.image;
    return ok({
        path: file,
        mediaType,
        bytes,
        width,
        height,
        data: Buffer.from(imageBytes).toString("base64"),
    });
}
export async function read(args, _params, context) {
    const files = access(context);
    const file_path = String(args.file_path ?? args.path ?? "");
    const tool = await import("@deepseek-ai/dsh-tool-fs");
    // DSH accepts a provider with readRegular. No extra stat grant is needed.
    const fs = {
        async readRegular(name) {
            const data = await files.read(name);
            return {
                status: "file",
                target: { targetKey: name, displayPath: name },
                info: { type: "file", size: data.length },
                content: new TextDecoder("utf-8", { fatal: true }).decode(data),
            };
        },
        processPath: (target) => target.displayPath,
    };
    // Preserve explicit large windows for Linope's process show line selectors.
    const readLimit = typeof args.limit === "number" && args.limit > 2000
        ? Math.min(args.limit, 10000)
        : 2000;
    const { value } = await invoke("read", { ...args, file_path }, context.signal, files.policy.cwd, { fs }, (ctx) => tool.apply(ctx, tool.Config({
        read: true,
        write: false,
        edit: false,
        readImage: false,
        readLimit,
        readMaxBytes: 51200 * Math.ceil(readLimit / 2000),
    })));
    const returned = value.lines.length;
    const end = value.offset + returned - 1;
    return ok({
        path: file_path,
        content: value.lines
            .map(({ number, text }) => String(number).padStart(6) + "|" + text)
            .join("\n"),
        lineCount: value.totalLines,
        returned,
        ...(end < value.totalLines ? { next_offset: end + 1 } : {}),
    });
}
// LocalFileSystem may perform its own reads, preflight and atomic renames.
// Give it a private copy and publish only through the request's file handle.
async function mutate(name, args, context) {
    const files = access(context);
    const file_path = String(args.file_path ?? args.path ?? "");
    if (!file_path.trim())
        throw new Error("file_path is required");
    if (name === "edit" &&
        (typeof args.old_string !== "string" ||
            typeof args.new_string !== "string" ||
            (args.replace_all !== undefined && typeof args.replace_all !== "boolean")))
        throw new Error("edit expects string old_string and new_string, and optional boolean replace_all");
    const target = await files.resolve(file_path, true);
    let operation = "edit";
    if (name === "apply_patch") {
        if (typeof args.input !== "string")
            throw new Error("apply_patch requires input");
        const { parsePatch } = await import("@deepseek-ai/dsh-fs-patch");
        const ops = parsePatch(args.input);
        if (ops.length !== 1)
            throw new Error("Use one apply_patch call per file");
        const op = ops[0];
        if (op.kind === "delete" ||
            (op.kind === "update" && op.moveTo !== undefined))
            throw new Error("Only Add File and Update File are authorized");
        if (path.relative(target, await files.resolve(op.path, true)))
            throw new Error("Patch path must match file_path");
        operation = op.kind;
    }
    const [{ LocalFileSystem }, tool] = await Promise.all([
        import("@deepseek-ai/dsh-fs-local"),
        import("@deepseek-ai/dsh-tool-fs"),
    ]);
    return staged(async (dir) => {
        const copy = path.join(dir, "target");
        const before = operation === "add" ? undefined : await files.read(target);
        if (before)
            await writeFile(copy, before);
        // Never pass a user path to the local provider, including absolute paths.
        class SingleFile extends LocalFileSystem {
            async resolve() {
                const resolved = await super.resolve(copy);
                return { ...resolved, displayPath: file_path };
            }
        }
        const { value } = await invoke(name, { ...args, file_path }, context.signal, dir, {}, (ctx) => {
            const fs = new SingleFile(ctx, LocalFileSystem.Config({ cwd: dir }));
            ctx.set("fs", fs);
            tool.apply(ctx, tool.Config({
                read: false,
                readImage: false,
                write: false,
                edit: name === "edit",
                applyPatch: name === "apply_patch",
            }));
        });
        if (name === "apply_patch" && value.operations?.[0]?.status !== "completed")
            throw new Error("Patch was not completed");
        let after = await readFile(copy, "utf8");
        // The DSH text provider decodes away an existing UTF-8 signature.
        if (before?.subarray(0, 3).equals(Buffer.from([0xef, 0xbb, 0xbf])) &&
            !after.startsWith("\uFEFF"))
            after = "\uFEFF" + after;
        if (before && !before.equals(await files.read(target)))
            throw new Error("File changed during edit. Read it again.");
        context.signal?.throwIfAborted();
        await files.write(target, after, undefined, operation === "add");
        return ok({
            path: file_path,
            operation,
            bytes: Buffer.byteLength(after),
            ...(name === "edit"
                ? {
                    replacements: args.replace_all
                        ? before.toString().split(String(args.old_string)).length - 1
                        : 1,
                }
                : {}),
        });
    });
}
export const edit = (args, _params, context) => mutate("edit", args, context);
export const apply_patch = (args, _params, context) => mutate("apply_patch", args, context);
// ripgrep cannot consume a Linope grant. Project authorized names only for
// find; only grep has access to file contents. Never point rg at the workspace.
async function projectSearch(args, context, namesOnly, run) {
    const files = access(context);
    const root = await files.stat(String(args.path ?? "."));
    const base = namesOnly ? root.path : files.policy.cwd;
    if (namesOnly && !root.is_dir)
        throw new Error("Expected a directory");
    return staged(async (dir) => {
        const directories = new Map();
        function destination(source) {
            const relative = path.relative(base, source);
            if (relative.startsWith(".." + path.sep) ||
                relative === ".." ||
                path.isAbsolute(relative))
                throw new Error("Search outside the workspace is not supported");
            return path.join(dir, relative);
        }
        function ensureDirectory(folder) {
            if (!directories.has(folder))
                directories.set(folder, mkdir(folder, { recursive: true }));
            return directories.get(folder);
        }
        async function project(source) {
            context.signal?.throwIfAborted();
            const dest = destination(source);
            await ensureDirectory(path.dirname(dest));
            if (namesOnly) {
                const info = await files.stat(source);
                if (info.is_dir)
                    return;
                await writeFile(dest, "");
                const time = new Date(info.mtime_ms);
                await utimes(dest, time, time);
                return;
            }
            const data = await files.read(source);
            if (!root.is_dir)
                new TextDecoder("utf-8", { fatal: true }).decode(data);
            await writeFile(dest, data);
        }
        const searchPath = destination(root.path);
        if (root.is_dir) {
            await ensureDirectory(searchPath);
            let start = root.path;
            if (namesOnly) {
                const parts = String(args.pattern).split("/");
                if (parts.includes("..") || path.isAbsolute(String(args.pattern)))
                    throw new Error("Invalid find pattern");
                const prefix = [];
                // A single literal basename can match at any depth.
                while (String(args.pattern).includes("/") &&
                    parts.length &&
                    /^[\w .-]+$/.test(parts[0]))
                    prefix.push(parts.shift());
                start = path.join(root.path, ...prefix);
                if (!inside(root.path, start))
                    throw new Error("Invalid find prefix");
                if (prefix.length) {
                    try {
                        const entry = await files.stat(start);
                        if (!entry.is_dir) {
                            if (!parts.length)
                                await project(start);
                            return run(dir, searchPath);
                        }
                    }
                    catch (err) {
                        if (!["ENOENT", "ENOTDIR"].includes(err.code ?? ""))
                            throw err;
                        return run(dir, searchPath);
                    }
                }
            }
            const entries = walk(start, files);
            // Keep the pipeline bounded. Drain pending writes before removing the
            // directory on any failure, including cancellation of the caller.
            const worker = async () => {
                for await (const file of entries)
                    await project(file);
            };
            const workers = await Promise.allSettled(Array.from({ length: 32 }, worker));
            for (const job of workers) {
                if (job.status === "rejected")
                    throw job.reason;
            }
        }
        else
            await project(root.path);
        return run(dir, searchPath);
    });
}
export async function find(args, _params, context) {
    const requested = String(args.path ?? ".");
    if (args.pattern === undefined) {
        const fs = await grantedFs(context);
        const dir = await access(context).resolve(requested, false, undefined, "list");
        const rows = await fs.listDir(await fs.resolve(dir), context.signal);
        return ok({
            path: requested,
            entries: rows.map(({ name, type }) => ({
                name,
                kind: type === "directory" ? "dir" : "file",
            })),
        });
    }
    if (typeof args.pattern !== "string" || !args.pattern.trim())
        throw new Error("Expected a non-empty pattern");
    const pattern = args.pattern.replaceAll("\\", "/");
    const tool = await import("@deepseek-ai/dsh-tool-fs-search");
    return projectSearch({ ...args, pattern }, context, true, async (dir) => {
        const { value } = await invoke("glob", { pattern }, context.signal, dir, { subprocess: await subprocess() }, (ctx) => tool.apply(ctx, tool.Config({ sampleOverCapGlobResults: false })));
        // DSH runs rg --sort=modified (oldest first). Take just the newest page.
        const files = value.paths
            .slice(-tool.GLOB_MAX_RESULTS)
            .reverse()
            .map((p) => p.replaceAll(path.sep, "/"));
        return ok({
            path: requested,
            files,
            count: files.length,
            total: value.paths.length,
            truncated: value.paths.length > files.length,
            ...(value.incomplete ? { incomplete: value.incomplete } : {}),
        });
    });
}
export async function search(args, context) {
    const tool = await import("@deepseek-ai/dsh-tool-fs-search");
    return projectSearch(args, context, false, async (dir, searchPath) => {
        const result = await invoke("grep", { ...args, path: searchPath }, context.signal, dir, { subprocess: await subprocess() }, (ctx) => tool.applyGrepTool(ctx, {
            maxMatches: tool.GREP_MAX_MATCHES,
            maxLineBytes: tool.GREP_MAX_LINE_BYTES,
            maxMetaBytes: tool.SEARCH_META_MAX_BYTES,
            rawOutputMaxBytes: tool.RAW_OUTPUT_MAX_BYTES,
            graceMs: tool.SEARCH_GRACE_MS,
            stderrMaxBytes: tool.SEARCH_STDERR_MAX_BYTES,
            timeoutMs: tool.SEARCH_TIMEOUT_MS,
        }));
        return {
            text: result.render(),
            matches: result.value.matches,
            limit: tool.GREP_MAX_MATCHES,
        };
    });
}
export async function grep(args, _params, context) {
    const { matches, limit } = await search(args, context);
    const groups = Object.create(null);
    for (const row of matches.slice(0, limit))
        (groups[row.path.replaceAll(path.sep, "/")] ??= []).push({
            line: row.lineNumber,
            text: row.line,
        });
    return ok({
        path: String(args.path ?? "."),
        matches: groups,
        count: Math.min(limit, matches.length),
        truncated: matches.length > limit,
    });
}
