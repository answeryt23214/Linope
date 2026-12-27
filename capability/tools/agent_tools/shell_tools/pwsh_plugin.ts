import { AsyncLocalStorage } from "node:async_hooks";
import { resolve } from "node:path";
import { managedCommand } from "./shell.js";
import { executeTool, subprocess, toolContext } from "../harness.js";
import { schemas } from "../../schema.js";
import {
  failure,
  object,
  ok,
  type CapabilityContext,
  type JsonObject,
} from "../../../types.js";

export const tool_schemas = () => schemas("tools.pwsh");

type Commands = NonNullable<CapabilityContext["commands"]>;

// The DSH registry lives for one LP instance. Authorizations are per call,
// including concurrent calls and the asynchronous launch of a promoted job.
const launch = new AsyncLocalStorage<{
  prepare: NonNullable<Commands["prepare"]>;
  managed: boolean;
}>();

async function powerShell() {
  const [
    tool,
    { PwshLocalExecutor, ENCODING_PREAMBLE },
    { LocalJobRegistry },
    jobs,
    { ShellEnvRegistry },
    ctx,
  ] = await Promise.all([
    import("@deepseek-ai/dsh-tool-pwsh"),
    import("@deepseek-ai/dsh-pwsh-local"),
    import("@deepseek-ai/dsh-jobs-local"),
    import("@deepseek-ai/dsh-tool-jobs"),
    import("@deepseek-ai/dsh-shell-env"),
    toolContext({ subprocess: await subprocess() }),
  ]);
  class GrantedPowerShell extends PwshLocalExecutor {
    override async execute(spec: Parameters<typeof this.argv>[0]) {
      const grant = launch.getStore();
      if (!grant) throw new Error("Missing PowerShell authorization");
      const argv = this.argv(spec);
      // Constrained Language disallows the .NET encoding constructor.
      if (
        process.platform === "win32" &&
        grant.managed &&
        argv.at(-1) === ENCODING_PREAMBLE + spec.command
      )
        argv[argv.length - 1] = spec.command;
      return this.executeArgv(
        spec,
        async () => (await grant.prepare(argv, spec.workdir)).argv,
      );
    }
  }
  try {
    ctx.set("shellEnv", new ShellEnvRegistry(ctx));
    ctx.set("shell", new GrantedPowerShell(ctx, PwshLocalExecutor.Config({})));
    ctx.set("jobs", new LocalJobRegistry(ctx, LocalJobRegistry.Config({})));
    jobs.apply(ctx, jobs.Config({}));
    tool.apply(ctx, tool.Config({}));
    // tool-pwsh registers its job-aware variant through Cordis injection.
    await ctx.fiber.await();
    return ctx;
  } catch (error) {
    await ctx.fiber.dispose();
    throw error;
  }
}

export function create(context: CapabilityContext) {
  let runtime: ReturnType<typeof powerShell> | undefined;
  let closed = false;
  async function load(
    kind: string,
    body: unknown,
    params: JsonObject = {},
    request = context,
  ) {
    if (kind !== "tool") throw new Error(`Unsupported resource kind: ${kind}`);
    try {
      request.signal?.throwIfAborted();
      // Multi-tool LPs receive {name, arguments}. Keep direct CLI commands too.
      const call = typeof body === "string" ? { command: body } : object(body);
      const name = String(call.name ?? "pwsh");
      const args =
        call.name === undefined ? call : object(call.arguments ?? {});
      const cwd = String(request.cwd || params.workspace || process.cwd());
      const workdir =
        name === "pwsh" ? resolve(cwd, String(args.workdir ?? ".")) : cwd;
      const commands =
        !request.execution && request.commands
          ? request.commands
          : (await managedCommand(request, workdir)).commands;
      if (!commands.prepare)
        throw new Error("Sandbox command preparation unavailable");
      if (closed) throw new Error("PowerShell instance closed");
      const ctx = await (runtime ??= powerShell());
      const input =
        name === "pwsh"
          ? { description: args.command, ...args, workdir }
          : args;
      const result = await launch.run(
        {
          prepare: commands.prepare.bind(commands),
          managed: !!request.execution,
        },
        () =>
          executeTool<JsonObject | JsonObject[]>(
            ctx,
            name,
            input,
            request.signal,
          ),
      );
      const value = result.value;
      return ok({
        ...(Array.isArray(value) ? { jobs: value } : value),
        text: result.render(),
      });
    } catch (error) {
      return failure(error);
    }
  }
  return Object.assign(load, {
    async dispose() {
      if (closed) return;
      closed = true;
      if (runtime) await (await runtime).fiber.dispose();
    },
  });
}

// Direct module callers have no LP process. Keep their jobs scoped to the
// caller's context, never to a global workspace or the whole Node process.
const direct = new WeakMap<CapabilityContext, ReturnType<typeof create>>();
export function load(
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
) {
  let run = direct.get(context);
  if (!run) direct.set(context, (run = create(context)));
  return run(kind, body, params);
}

export const PLUGIN_NAME = "pwsh";
export const PLUGIN_VERSION = "1.0";
