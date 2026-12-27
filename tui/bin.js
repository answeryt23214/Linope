#!/usr/bin/env node
import {
  KernelService,
  kernelBinary,
  locations,
} from "../scripts/kernel-service.mjs";
import { existsSync } from "node:fs";
import { spawn } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const hinted = process.env.LINOPE_ROOT?.trim();
const root = hinted
  ? resolve(hinted)
  : resolve(dirname(fileURLToPath(import.meta.url)), "..");
const args = process.argv.slice(2);
const body = args.indexOf("--");
const at = args.findIndex(
  (arg, i) => arg === "--workspace" && (body < 0 || i < body),
);
if (at >= 0 && (!args[at + 1] || args[at + 1] === "--")) {
  console.error("--workspace requires a directory");
  process.exit(2);
}
const workspace = locations({
  install: root,
  workspace: at >= 0 ? args[at + 1] : undefined,
}).workspace;
if (at >= 0) args.splice(at, 2);
process.env.LINOPE_WORKSPACE = workspace;

function npmCli(name) {
  const script = resolve(
    dirname(process.execPath),
    "node_modules",
    "npm",
    "bin",
    `${name}-cli.js`,
  );
  return existsSync(script) ? script : "";
}

function run(command, commandArgs, options = {}) {
  const child = spawn(command, commandArgs, {
    cwd: options.cwd || process.cwd(),
    env: options.env || process.env,
    stdio: "inherit",
    windowsHide: false,
    shell: Boolean(options.shell),
  });
  child.on("exit", (code, signal) => {
    if (signal) {
      process.kill(process.pid, signal);
      return;
    }
    process.exit(code ?? 1);
  });
  child.on("error", (error) => {
    process.stderr.write(`${error.message}\n`);
    process.exit(1);
  });
}

function openTerminal() {
  const entry = resolve(root, "tui", "main.ts");
  const tsx = resolve(root, "node_modules", "tsx", "dist", "cli.mjs");
  const env = {
    ...process.env,
    LINOPE_ROOT: process.env.LINOPE_ROOT?.trim() || root,
  };
  if (existsSync(tsx)) {
    run(process.execPath, [tsx, entry], { env });
    return;
  }
  const npx = npmCli("npx");
  if (npx) {
    run(process.execPath, [npx, "--yes", "tsx", entry], { env });
    return;
  }
  run(
    process.platform === "win32" ? "npx.cmd" : "npx",
    ["--yes", "tsx", entry],
    {
      env,
      shell: process.platform === "win32",
    },
  );
}

function openDesktop() {
  const desktop = resolve(root, "ui");
  if (!existsSync(resolve(desktop, "package.json"))) {
    process.stderr.write(
      "The Linope desktop files are not available in this checkout.\n",
    );
    process.exit(1);
  }
  const npm = npmCli("npm");
  if (npm) {
    run(process.execPath, [npm, "run", "desktop"], {
      cwd: desktop,
      env: {
        ...process.env,
        LINOPE_ROOT: process.env.LINOPE_ROOT?.trim() || root,
      },
    });
    return;
  }
  run(process.platform === "win32" ? "npm.cmd" : "npm", ["run", "desktop"], {
    shell: process.platform === "win32",
    cwd: desktop,
    env: {
      ...process.env,
      LINOPE_ROOT: process.env.LINOPE_ROOT?.trim() || root,
    },
  });
}

if (args[0] === "kernel") {
  const binary = kernelBinary(root);
  if (!binary) {
    process.stderr.write(
      "内核尚未构建。请先在 kernel 目录执行 cargo build。\n",
    );
    process.exit(1);
  }
  const command = args[1] || "status";
  const verb = command === "start" ? "serve" : command;
  run(binary, [verb, "--workspace", workspace, "--install", root]);
} else if (args.length === 0 || (args.length === 1 && args[0] === "terminal")) {
  openTerminal();
} else if (args.length === 1 && args[0] === "desktop") {
  openDesktop();
} else {
  const service = new KernelService({ install: root, workspace });
  try {
    await service.connect();
    const runtime = args[0] === "log" && args[1] === "runtime";
    const params = { view: "diagnostic", limit: 100 };
    for (let i = 2; i < args.length; i += 1) {
      if (args[i] === "--request" || args[i] === "--request-id") params.request_id = args[++i];
      else if (args[i] === "--pid") params.pid = Number(args[++i]);
      else if (args[i] === "--instance") params.instance_id = args[++i];
      else if (args[i] === "--keyword" || args[i] === "--q") params.keyword = args[++i];
    }
    const result = runtime
      ? await service.call("context.search", params)
      : await service.call("command.execute", {
          argv: args,
          request_id: "req_" + crypto.randomUUID(),
        });
    process.stdout.write(JSON.stringify(result) + "\n");
  } catch (error) {
    process.stderr.write(error.message + "\n");
    process.exitCode = 2;
  } finally {
    service.close();
  }
}
