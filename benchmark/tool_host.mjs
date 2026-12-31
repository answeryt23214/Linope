// Shared LP packaging and transport for the Linope benchmark installations.
import { spawn, spawnSync } from "node:child_process";
import { existsSync, readFileSync, realpathSync } from "node:fs";
import { copyFile, mkdir, readdir, symlink, utimes, writeFile } from "node:fs/promises";
import { basename, dirname, isAbsolute, join, relative, resolve } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { KernelService, kernelBinary } from "../scripts/kernel-service.mjs";
import { digest, packLp, readLp, writeLp } from "../capability/scripts/lp.mjs";
import { serve } from "../capability/dist/program.js";
import { failure, ok } from "../capability/dist/types.js";
import { walk } from "../capability/dist/sandbox/access.js";
import { stageEntries, withScratch, withWriteLock } from "../capability/dist/tools/agent_tools/harness.js";
import { managedCommand } from "../capability/dist/tools/agent_tools/shell_tools/shell.js";
import { killOwnedProcess } from "../capability/dist/sandbox/commands.js";

const here = dirname(fileURLToPath(import.meta.url));
const root = dirname(here);
const cap = join(root, "capability");
const python = (env) =>
  join(here, ".venv", env, process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
const shells = new Set(["pwsh", "bash"]);
const fileOps = ["read", "write", "edit"];

async function installPackage(path, bytes) {
  if (!existsSync(path) || !readFileSync(path).equals(bytes)) await writeLp(path, bytes);
}

// File search (find/grep) stays available. This does not change shell networking.
function webTool(descriptor) {
  return (
    descriptor.module?.includes("/web_search_tools/") ||
    descriptor.schemas?.some(({ name }) => name === "web_search" || name === "web_fetch")
  );
}

export async function prepare(family) {
  if (!["dsh", "pi", "agentscope"].includes(family)) throw Error("Unknown tool family");
  const scope = family === "agentscope";
  if (scope && !existsSync(python("agentscope-tools")))
    throw Error("Missing benchmark/.venv/agentscope-tools");
  const install = join(here, ".venv", "linope-" + family);
  const plugins = join(install, "plugins");
  await mkdir(plugins, { recursive: true });
  await mkdir(join(install, ".lp-cache"), { recursive: true });
  await mkdir(join(install, "dist"), { recursive: true });
  for (const [source, link] of [
    [cap, "capability"],
    [join(cap, "node_modules"), ".lp-cache/node_modules"],
  ]) {
    const target = join(install, link);
    if (!existsSync(target)) await symlink(source, target, "junction");
    if (realpathSync(target) !== realpathSync(source)) throw Error("Unexpected installation link " + target);
  }
  const binary = kernelBinary(root);
  const dest = join(install, "dist", basename(binary));
  if (!existsSync(dest) || digest(readFileSync(binary)) !== digest(readFileSync(dest)))
    await copyFile(binary, dest);
  const names =
    family === "dsh"
      ? []
      : [...(scope ? ["file_ops"] : fileOps), "read_image", "find", "grep", "pwsh", "bash"];
  const expected = new Set(names.map((n) => "tools." + n + ".lp"));
  for (const file of await readdir(join(root, "plugins"))) {
    if (!file.endsWith(".lp") || (family !== "dsh" && file.startsWith("tools."))) continue;
    let bytes = readFileSync(join(root, "plugins", file));
    if (webTool(readLp(bytes).descriptor)) continue;
    expected.add(file);
    if (file === "context_scheduler.linope_scheduler.lp") {
      const scheduler = readLp(bytes, { loadProgram: true, loadPrompts: true });
      scheduler.prompts["identity.md"] = readFileSync(
        join(cap, "prompt/prompt_card/context_scheduler/identity.md"),
      );
      bytes = packLp(scheduler);
    }
    await installPackage(join(plugins, file), bytes);
  }
  // The kernel scans both locations. Refuse stale packages without deleting them.
  for (const file of await readdir(install)) {
    if (file.endsWith(".lp")) throw Error("Unexpected benchmark plugin " + file);
  }
  for (const file of await readdir(plugins)) {
    if (file.endsWith(".lp") && !expected.has(file)) throw Error("Unexpected benchmark plugin " + file);
  }
  // Keep the two families' identically named LPs out of the global plugin scan.
  // The source packages own the tool prompt, schema, resource grants and entry.
  for (const name of names) {
    const file = "tools." + name + ".lp";
    const bytes = readFileSync(join(here, scope ? "agent-scope" : "pi", file));
    const { descriptor, prompts } = readLp(bytes, { loadPrompts: true });
    if (descriptor.id + ".lp" !== file || !prompts["tool.md"]?.length || webTool(descriptor))
      throw Error("Invalid benchmark tool " + file);
    await installPackage(join(plugins, file), bytes);
  }
  return install;
}

async function checkTools(install, workspace) {
  const expected = [];
  for (const dir of [install, join(install, "plugins")]) {
    for (const file of await readdir(dir)) {
      if (!file.endsWith(".lp")) continue;
      const { descriptor } = readLp(readFileSync(join(dir, file)));
      if (webTool(descriptor)) throw Error("实验环境禁止使用网页工具 " + descriptor.id);
      if (descriptor.id.startsWith("tools.")) expected.push(descriptor.id);
    }
  }
  // A live workspace kernel takes precedence over LINOPE_ROOT in the CLI.
  if (!workspace || !existsSync(join(workspace, ".linope/access.key"))) return;
  const peer = new KernelService({ install, workspace });
  try {
    await peer.connect();
    const { capabilities } = await peer.call("capability.list");
    const live = capabilities.map((c) => c.id).filter((id) => id.startsWith("tools."));
    if (live.sort().join() !== expected.sort().join())
      throw Error("工作区正在使用其他工具组，请使用独立的实验工作区");
  } finally {
    peer.close();
  }
}

// The batch driver initializes the kernel before run.py submits the question.
async function scienceInstall(workspace) {
  const selected = realpathSync(process.env.LINOPE_ROOT?.trim() || root);
  const install = selected === realpathSync(root) ? await prepare("dsh") : selected;
  await checkTools(install, workspace);
  return install;
}

export async function run(family, args) {
  if (!args.length || args[0] === "--prepare") return console.log(await prepare(family));
  const env = { ...process.env };
  if (!args.includes("--score-only")) {
    env.LINOPE_ROOT = await prepare(family);
    if (args[0] !== "sab") await checkTools(env.LINOPE_ROOT, env.LINOPE_WORKSPACE);
  }
  const result = spawnSync(python("python"), [join(here, "run.py"), ...args], { env, stdio: "inherit" });
  if (result.error) throw result.error;
  process.exitCode = result.status ?? 1;
}

// Native rg/fd/Glob traverse directories themselves. Only stage granted entries.
async function search(name, args, ctx, invoke) {
  const files = ctx.files;
  if (typeof args.pattern !== "string" || !args.pattern) throw Error("Expected a search pattern");
  if (name === "find" && (isAbsolute(args.pattern) || args.pattern.split(/[\\/]/).includes("..")))
    throw Error("Expected a relative glob inside the search directory");
  const target = await files.stat(args.path ?? ".");
  const base = target.is_dir ? target.path : dirname(target.path);
  if (!target.is_dir && name === "find") throw Error("Expected a directory");
  return withScratch(async (dir) => {
    const content = name === "grep";
    await stageEntries(target.is_dir ? walk(base, files) : [target.path], base, dir, async (src, dest) => {
      ctx.signal.throwIfAborted();
      await writeFile(dest, content ? await files.read(src) : "");
      if (!content) {
        const time = new Date((await files.stat(src)).mtime_ms);
        await utimes(dest, time, time);
      }
    });
    const path = join(dir, relative(base, target.path));
    const result = JSON.parse(await invoke({ ...args, path }));
    if (result.text) result.text = result.text.replaceAll(dir, () => base);
    return JSON.stringify(result);
  });
}

// A single Python worker belongs to a serial LP instance. Python never receives
// the kernel credential. File and shell operations use this call's grants.
function agentScope() {
  const child = spawn(
    python("agentscope-tools"),
    ["-I", "-B", "-u", "-X", "utf8", join(here, "agentscope_run.py"), "--worker"],
    { windowsHide: true, detached: process.platform !== "win32", stdio: ["pipe", "pipe", "inherit"] },
  );
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  const send = (data) => child.stdin.write(JSON.stringify(data) + "\n");
  let stopped = false;
  function dispose() {
    if (!stopped && child.pid && child.exitCode === null) killOwnedProcess(child.pid);
    stopped = true;
  }
  child.on("error", dispose);
  child.on("exit", () => {
    stopped = true;
  });
  child.stdin.on("error", dispose);
  return {
    dispose,
    get stopped() {
      return stopped;
    },
    async invoke(name, args, ctx, execute) {
      const file = args.file_path && resolve(ctx.cwd, args.file_path);
      ctx.signal.addEventListener("abort", dispose, { once: true });
      try {
        send({ name, args: { ...args, file_path: file }, cwd: ctx.cwd });
        for (;;) {
          const { value, done } = await lines.next();
          if (done) throw Error("AgentScope worker stopped");
          const msg = JSON.parse(value);
          if ("error" in msg) throw Error(msg.error || "AgentScope failed");
          if (msg.result) return ok(msg.result);
          try {
            switch (msg.op) {
              case "stat":
                send(
                  await ctx.files.stat(file).catch((e) => {
                    if (e.code === "ENOENT") return null;
                    throw e;
                  }),
                );
                break;
              case "read":
                send((await ctx.files.read(file)).toString("base64"));
                break;
              case "write":
                await ctx.files.write(file, msg.text);
                send(true);
                break;
              case "exec":
                send(await execute(msg.argv, msg.timeout));
                break;
              default:
                throw Error("Unknown tool operation");
            }
          } catch (error) {
            send({ error: error.message });
          }
        }
      } finally {
        ctx.signal.removeEventListener("abort", dispose);
      }
    },
  };
}

export async function host(family, group) {
  const scope = family === "agentscope";
  const pi = scope ? null : await import("./pi_run.mjs");
  await serve((id) => {
    let worker = pi;
    return {
      name: id,
      schemas: [],
      dispose: () => worker?.dispose?.(),
      async load(kind, body, _options, ctx) {
        try {
          if (kind !== "tool") throw Error("Expected a tool call");
          const name = group === "file_ops" ? body.name : group;
          const args = group === "file_ops" ? body.arguments : body;
          if (group === "file_ops" && !fileOps.includes(name)) throw Error("Unknown file operation");
          if (args.run_in_background) throw Error("Background jobs are not supported");
          if (
            args.timeoutMs != null &&
            (!Number.isSafeInteger(args.timeoutMs) || args.timeoutMs < 1 || args.timeoutMs > 2147483647)
          )
            throw Error("Invalid timeoutMs");
          const execute = async (argv, timeoutMs) => {
            if (!shells.has(group)) throw Error("No shell grant");
            if (timeoutMs != null && (!Number.isFinite(timeoutMs) || timeoutMs <= 0 || timeoutMs > 2147483647))
              throw Error("Invalid command timeout");
            const { cwd, commands } = await managedCommand(ctx, args.workdir ?? ".");
            return commands.run(argv, { cwd, timeoutMs: timeoutMs ?? null, signal: ctx.signal });
          };
          const invoke = (input) => {
            ctx.signal.throwIfAborted();
            if (scope && (!worker || worker.stopped)) worker = agentScope();
            return worker.invoke(name, input, ctx, execute);
          };
          if (name === "grep" || (name === "find" && args.pattern !== undefined))
            return await search(name, args, ctx, invoke);
          if (name === "find" && scope) {
            const path = args.path ?? ".";
            const entries = (await ctx.files.list(path)).map((d) => ({
              name: d.name,
              kind: d.isDirectory() ? "dir" : "file",
            }));
            return ok({ path, entries });
          }
          if (name === "write" || name === "edit")
            return await withWriteLock(ctx, args.file_path, () => invoke(args));
          return await invoke(args);
        } catch (error) {
          return failure(error);
        }
      },
    };
  }, "tools." + group);
}

if (import.meta.main) {
  if (process.argv[2] === "--sab-root") console.log(await scienceInstall(process.argv[3]));
  else await run("agentscope", process.argv.slice(2));
}
