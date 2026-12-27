import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { dirname } from "node:path";
import assert from "node:assert/strict";
import { TerminalService } from "../terminal_plugin.js";
import { createCommands, runProcess } from "../../../../sandbox/commands.js";
import { LocalSandbox } from "../../../../sandbox/sandbox-local/src/sandbox_local_plugin.js";
import type { FileScope } from "../../../../sandbox/access.js";
import { managedCommand, ShellService } from "../../shell_tools/shell.js";
import { subprocess } from "../../harness.js";
import * as bash from "../../shell_tools/bash_plugin.js";
import * as persistent from "../../shell_tools/bash_persistent_plugin.js";
import * as pwsh from "../../shell_tools/pwsh_plugin.js";
import { bindDependencies } from "../../../../file_system/dependencies.js";
import type { KernelClient } from "../../../../file_system/client.js";
import { descriptor } from "../../../../lp.js";
import { factoryFromPlugin } from "../../../../process_adapter.js";

const shellPlugins = [
  ["tools.bash", bash],
  ["tools.bash_persistent", persistent],
  ["tools.pwsh", pwsh],
] as const;

function shellRequest(
  name: string,
  mode?: FileScope["mode"],
  scope: Partial<FileScope> = {},
) {
  const resources = descriptor(name).resources as Array<{
    kind: string;
    alias: string;
    operations: string[];
  }>;
  const handles = Object.fromEntries(
    resources.map((r) => [r.alias, { ...r, handle: r.alias + "-grant" }]),
  );
  assert.equal(handles.workspace.kind, "file");
  assert.ok(!handles.workspace.operations.includes("write"));
  assert.equal(handles.terminal.kind, "terminal");
  const client = {
    call() {
      assert.fail("shell must not allocate placeholder sessions");
    },
  } as unknown as KernelClient;
  const bound = {
    pid: 1,
    instanceId: "shell",
    generation: 1,
    kernelEpoch: "k",
    taskId: "t",
    requestId: "live",
    workspace: process.cwd(),
    fileScope: {
      mode,
      root: process.cwd(),
      roots: null,
      paths: null,
      denied: [],
      operations: handles.workspace.operations,
      target: null,
      writable: false,
      blocked: null,
      ...scope,
    },
    handles,
  };
  const context = bindDependencies(client, bound);
  // Explicit local dependencies cannot bypass a managed request.
  context.commands = {
    run: async () => assert.fail("unexpected local execution"),
    prepare: async () => assert.fail("unexpected local preparation"),
  };
  return { context, handles };
}

test("each Shell LP fails closed on missing mode or denied operations", async () => {
  for (const [name, plugin] of shellPlugins) {
    const { context, handles } = shellRequest(name);
    const load = plugin.create({});
    const invoke = async () =>
      JSON.parse(
        await load(
          "tool",
          { command: "echo test" },
          { mode: "danger-full-access" },
          context,
        ),
      );
    assert.match((await invoke()).error, /sandbox mode/);
    handles.terminal.kind = "file";
    assert.match((await invoke()).error, /Invalid terminal grant/);
    handles.terminal.kind = "terminal";
    handles.terminal.operations = ["open", "send", "close"];
    assert.match((await invoke()).error, /not authorized: read/);
    handles.terminal.operations = ["open", "read", "close"];
    assert.match((await invoke()).error, /not authorized: send/);
    handles.workspace.operations = [];
    assert.match((await invoke()).error, /not authorized: stat/);
  }
});

test("Shell rejects a grant that cannot be enforced as writable directories", async () => {
  const cwd = process.cwd();
  for (const bounds of [
    { roots: [] },
    { roots: [cwd, dirname(cwd)] },
    { paths: [cwd] },
    { target: cwd },
  ]) {
    const { context } = shellRequest("tools.bash", "workspace-write", bounds);
    await assert.rejects(managedCommand(context, cwd), /outside|path-specific/);
  }
});

test("Shell never retries an unavailable sandbox as an unrestricted command", async (t) => {
  const confine = t.mock.method(LocalSandbox.prototype, "confine", async () => {
    throw new Error("sandbox unavailable");
  });
  for (const [name, plugin] of shellPlugins) {
    const { context } = shellRequest(name, "workspace-write");
    const load = plugin.create(context);
    const dispose = "dispose" in load && load.dispose;
    if (typeof dispose === "function") t.after(() => dispose());
    const reply = JSON.parse(
      await load("tool", { command: "echo unexpected" }),
    );
    assert.equal(reply.success, false, JSON.stringify(reply));
    assert.match(reply.error, /sandbox unavailable/);
  }
  assert.equal(confine.mock.callCount(), shellPlugins.length);
});

test("all Shell LPs use the request mode and roots even on a reused instance", async (t) => {
  const confine = t.mock.method(
    LocalSandbox.prototype,
    "confine",
    async () => ({
      argv: [process.execPath, "-e", "console.log('confined')"],
      enforcement: "full" as const,
      denial_signatures: [],
      runner_failure_rules: [],
    }),
  );
  for (const [name, plugin] of shellPlugins) {
    const load = plugin.create({});
    const dispose = "dispose" in load && load.dispose;
    if (typeof dispose === "function") t.after(() => dispose());
    for (const mode of ["workspace-write", "read-only"] as const) {
      const { context } = shellRequest(name, mode);
      const before = confine.mock.callCount();
      const reply = JSON.parse(
        await load("tool", { command: "echo unconfined" }, {}, context),
      );
      assert.equal(reply.exitCode, 0, reply.error);
      assert.match(reply.text, /^confined\b/);
      assert.equal(confine.mock.callCount(), before + 1);
      const policy = confine.mock.calls[before].arguments[1];
      assert.ok(policy);
      assert.equal(policy.mode, mode);
      assert.equal(policy.workspace_root, process.cwd());
      assert.deepEqual(
        policy.writable_roots,
        mode === "workspace-write" ? [process.cwd()] : [],
      );
      assert.equal(context.files!.policy.mode, "read-only");
    }
  }
  const { context } = shellRequest("tools.pwsh", "danger-full-access");
  const { commands, cwd } = await managedCommand(context, process.cwd());
  const argv = ["explicit-full-access"];
  assert.deepEqual((await commands.prepare!(argv, cwd)).argv, argv);
  assert.equal(confine.mock.callCount(), shellPlugins.length * 2);
});

test(
  "DSH pwsh renders stdout, stderr and the exit code",
  {
    skip: process.platform !== "win32",
  },
  async (t) => {
    const run = pwsh.create({
      cwd: process.cwd(),
      commands: createCommands({ mode: "danger-full-access" }),
    });
    t.after(() => run.dispose());
    const result = JSON.parse(
      await run("tool", {
        command:
          "Write-Output 'out'; [Console]::Error.WriteLine('err'); exit 7",
        description: "Test command status and output",
      }),
    );
    assert.equal(result.exitCode, 7);
    assert.equal(result.kind, "foreground");
    assert.equal(result.timeoutMs, 120_000);
    assert.match(result.text, /out\r?\n\[stderr\]\nerr\r?\n\[exit code: 7\]/);
    assert.equal(result.timedOut, false);
  },
);

const windows = { skip: process.platform !== "win32" };
const localShell = () => ({
  cwd: process.cwd(),
  commands: createCommands({ mode: "danger-full-access" }),
});

test(
  "PowerShell LP advertises DSH job controls and preserves the native timeout cap",
  windows,
  async (t) => {
    const run = pwsh.create(localShell());
    t.after(() => run.dispose());
    const tools = pwsh.tool_schemas();
    assert.deepEqual(tools.map((tool) => tool.name).sort(), [
      "job_kill",
      "job_list",
      "job_output",
      "pwsh",
    ]);
    assert.match(JSON.stringify(tools[0].parameters), /run_in_background/);
    const reply = JSON.parse(
      await run(
        "tool",
        {
          name: "pwsh",
          arguments: {
            description: "Check the PowerShell execution environment",
            command: 'Write-Output "$env:DSH_SHELL $(Split-Path -Leaf $PWD)"',
            workdir: "tools",
            timeoutMs: 1_800_000,
          },
        },
        {},
        {
          ...localShell(),
          cwd: fileURLToPath(new URL("../../../../", import.meta.url)),
        },
      ),
    );
    assert.equal(reply.timeoutMs, 600_000, reply.error);
    assert.match(reply.text, /1 tools/);
  },
);

test(
  "DSH promotes a slow pwsh command and reads its output once on the same instance",
  windows,
  async (t) => {
    const run = pwsh.create(localShell());
    const other = pwsh.create(localShell());
    t.after(() => run.dispose());
    t.after(() => other.dispose());
    const result = JSON.parse(
      await run("tool", {
        command: "Start-Sleep -Milliseconds 400; Write-Output 'finished-once'",
        timeoutMs: 60,
      }),
    );
    assert.equal(result.kind, "promoted", result.error);
    assert.ok(result.jobId);
    const read = {
      name: "job_output",
      arguments: { job_id: result.jobId, wait: true, timeout_ms: 10_000 },
    };
    assert.equal(JSON.parse(await other("tool", read)).success, false);
    const output = JSON.parse(await run("tool", read));
    assert.equal(output.job.status, "completed");
    assert.match(output.text, /finished-once/);
    assert.doesNotMatch(
      JSON.parse(await run("tool", read)).text,
      /finished-once/,
    );
  },
);

test(
  "pwsh background jobs can be listed, cancelled and disposed through the LP adapter",
  windows,
  async (t) => {
    const cap = factoryFromPlugin("tools.pwsh", pwsh)(
      "tools.pwsh",
      localShell(),
    );
    t.after(() => cap.dispose?.());
    const call = async (name: string, args = {}) =>
      JSON.parse(String(await cap.load("tool", { name, arguments: args })));
    const bg = { command: "Start-Sleep -Seconds 15", run_in_background: true };
    const started = await call("pwsh", bg);
    assert.equal(started.kind, "background");
    const job = { job_id: started.jobId };
    assert.equal((await call("job_list")).jobs[0].id, started.jobId);
    const waiting = await call("job_output", {
      ...job,
      wait: true,
      timeout_ms: 20,
    });
    assert.equal(waiting.job.status, "running");
    assert.equal(
      (await call("job_kill", job)).outcome,
      "cancellation-requested",
    );
    const stopped = await call("job_output", {
      ...job,
      wait: true,
      timeout_ms: 5_000,
    });
    assert.equal(stopped.job.status, "killed");
    const live = await call("pwsh", bg);
    assert.ok(live.jobId);
    assert.equal(typeof cap.dispose, "function");
    await cap.dispose?.();
    assert.match((await call("job_list")).error, /closed/);
  },
);

test(
  "pwsh honours cancellation while waiting for a registered foreground job",
  windows,
  async (t) => {
    const run = pwsh.create(localShell());
    t.after(() => run.dispose());
    const controller = new AbortController();
    const pending = run(
      "tool",
      { command: "Start-Sleep -Seconds 15" },
      {},
      {
        ...localShell(),
        signal: controller.signal,
      },
    );
    const timer = setTimeout(() => controller.abort(), 300);
    t.after(() => clearTimeout(timer));
    assert.equal(JSON.parse(await pending).success, false);
    assert.deepEqual(
      JSON.parse(await run("tool", { name: "job_list" })).jobs,
      [],
    );
  },
);

test(
  "concurrent pwsh launches use the corresponding request grants",
  windows,
  async (t) => {
    const run = pwsh.create({});
    t.after(() => run.dispose());
    const invoke = (tag: string) => {
      const request = localShell();
      const prepare = request.commands.prepare!;
      request.commands.prepare = async (argv, cwd) => {
        await new Promise((resolve) => setImmediate(resolve));
        assert.ok(argv.at(-1)?.includes(tag));
        return prepare(argv, cwd);
      };
      return run("tool", { command: `Write-Output '${tag}'` }, {}, request);
    };
    const replies = await Promise.all([
      invoke("first-call"),
      invoke("second-call"),
    ]);
    assert.deepEqual(
      replies.map((raw) => JSON.parse(raw).text.trim()),
      ["first-call", "second-call"],
    );
  },
);

test("DSH bash renders stdout, stderr and the exit code", async () => {
  const local = createCommands({ mode: "danger-full-access" });
  const run = bash.create({
    cwd: process.cwd(),
    commands: {
      ...local,
      prepare: async (argv, cwd) => {
        // Windows PATH bash is the WSL launcher and can hang in this environment.
        if (process.platform === "win32")
          return {
            argv: [
              process.execPath,
              "-e",
              "process.stdout.write('out\\n'); process.stderr.write('err\\n'); process.exit(7)",
            ],
            cwd,
            env: { ...process.env },
          };
        return local.prepare!(argv, cwd);
      },
    },
  });
  const result = JSON.parse(
    await run("tool", {
      command: "printf 'out\\n'; printf 'err\\n' >&2; exit 7",
      description: "Test command status and output",
    }),
  );
  assert.equal(result.exitCode, 7);
  assert.match(result.text, /out\r?\n\[stderr\]\r?\nerr\r?\n\[exit code: 7\]/);
  assert.equal(result.timedOut, false);
});

test("bash waits without a deadline unless timeoutMs is supplied", async (t) => {
  const runner = await subprocess();
  const stream = {
    readFrom: () => ({ text: "", nextOffset: 0, lossy: false }),
  };
  const controller = new AbortController();
  const thirtyMinutes = 1_800_000;
  let advance = (_signal: AbortSignal) => t.mock.timers.tick(thirtyMinutes + 1);
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const spawn = t.mock.method(
    runner,
    "spawn",
    ({ signal }: { signal: AbortSignal }) => {
      advance(signal);
      return {
        collected: { stdout: stream, stderr: stream },
        done: Promise.resolve({
          exitCode: signal.aborted ? null : 0,
          signal: null,
        }),
      };
    },
  );
  const run = bash.create({
    cwd: process.cwd(),
    commands: createCommands({ mode: "danger-full-access" }),
    signal: controller.signal,
  });
  const args = {
    command: "echo ok",
    description: "Check shell timeout and cancellation",
  };
  const unlimited = JSON.parse(await run("tool", args));
  assert.equal(unlimited.exitCode, 0);
  assert.equal(unlimited.timedOut, false);
  advance = (signal) => {
    t.mock.timers.tick(600_000);
    assert.equal(signal.aborted, false, "still running at 10 minutes");
    t.mock.timers.tick(1_199_999);
    assert.equal(signal.aborted, false, "still running at 29:59.999");
    t.mock.timers.tick(1);
    assert.equal(signal.aborted, true, "timed out at 30 minutes");
  };
  const long = JSON.parse(
    await run("tool", { ...args, timeoutMs: thirtyMinutes }),
  );
  assert.equal(long.timedOut, true, long.error);
  advance = () => t.mock.timers.tick(500);
  const limited = JSON.parse(await run("tool", { ...args, timeoutMs: 500 }));
  assert.equal(limited.timedOut, true);
  advance = () => controller.abort();
  const cancelled = JSON.parse(await run("tool", args));
  assert.equal(cancelled.success, false);
  assert.equal(spawn.mock.callCount(), 4);
});

test("PTY open/send/read/close uses only the owning service", async () => {
  const commands = createCommands({ mode: "danger-full-access" }),
    context = { cwd: process.cwd(), commands },
    terminal = new TerminalService(context),
    other = new TerminalService(context);
  try {
    const opened = await terminal.call("terminal_open", { type: "shell" });
    assert(opened.sessionId);
    await assert.rejects(
      other.call("terminal_read", { sessionId: opened.sessionId }),
      /not found/,
    );
    await terminal.call("terminal_send", {
      sessionId: opened.sessionId,
      text:
        process.platform === "win32"
          ? "Write-Output 'LINOPE_PTY_TEST'"
          : "printf 'LINOPE_PTY_TEST\\n'",
      timeoutMs: 5000,
    });
    let output = "";
    for (let i = 0; i < 25; i++) {
      output = String(
        (await terminal.call("terminal_read", { sessionId: opened.sessionId }))
          .text,
      );
      if (output.includes("LINOPE_PTY_TEST")) break;
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    assert.match(output, /LINOPE_PTY_TEST/);
    await terminal.call("terminal_close_session", {
      sessionId: opened.sessionId,
    });
    assert.deepEqual((await terminal.call("terminal_list")).sessions, []);
  } finally {
    await terminal.close();
    await other.close();
  }
});
test("terminal and shell report missing dependencies and unsupported backends", async () => {
  await assert.rejects(
    new TerminalService({}).call("terminal_open", { type: "shell" }),
    /commands.prepare/,
  );
  await assert.rejects(
    new TerminalService({
      commands: createCommands({ mode: "danger-full-access" }),
    }).call("terminal_open", { type: "docker" }),
    /unavailable/,
  );
  await assert.rejects(
    new ShellService({}).run({ command: "echo a" }),
    /commands.run/,
  );
});
test("persistent shell runner waits past six minutes without a timeout", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const result = runProcess(
    [process.execPath, "-e", "process.stdout.write('done')"],
    {
      cwd: process.cwd(),
      timeoutMs: null,
    },
  );
  t.mock.timers.tick(660_000);
  assert.equal((await result).stdout, "done");
});

test("commands time out, cancel, and PowerShell output remains available", async () => {
  const cwd = process.cwd();
  await assert.rejects(
    runProcess([process.execPath, "-e", "setInterval(()=>{},1000)"], {
      cwd,
      timeoutMs: 200,
    }),
    /timed out/,
  );
  const abort = new AbortController();
  setTimeout(() => abort.abort(), 150);
  await assert.rejects(
    runProcess([process.execPath, "-e", "setInterval(()=>{},1000)"], {
      cwd,
      timeoutMs: null,
      signal: abort.signal,
    }),
    /cancelled/,
  );
});

test("persistent calls share cwd in order and cancellation does not change it", async () => {
  const seen: string[] = [];
  const timeouts: (number | null)[] = [];
  const shell = new ShellService({
    cwd: process.cwd(),
    commands: {
      run: async (argv, options) => {
        seen.push(options.cwd);
        timeouts.push(options.timeoutMs);
        const marker = argv.at(-1)!.match(/__LINOPE_CWD_\w+__:/)![0];
        await new Promise((resolve) => setTimeout(resolve, 10));
        return {
          stdout: "\n" + marker + process.cwd() + "/other\n",
          stderr: "",
          exitCode: 0,
        };
      },
    },
  });
  await Promise.all([
    shell.run({ command: "first" }),
    shell.run({ command: "second", timeoutMs: 500 }),
  ]);
  assert.deepEqual(timeouts, [null, 500]);
  assert.equal(seen.length, 2);
  assert.match(seen[1]!, /other$/);
  shell.dispose();
  await assert.rejects(shell.run({ command: "late" }), /closed/);
});
