import { managedCommand } from "./shell.js";
import { invoke, subprocess } from "../harness.js";
import { schemas } from "../../schema.js";
import {
  failure,
  object,
  ok,
  type CapabilityContext,
  type JsonObject,
} from "../../../types.js";

export const tool_schemas = () => schemas("tools.bash");

export async function load(
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
) {
  if (kind !== "tool") throw new Error(`Unsupported resource kind: ${kind}`);
  try {
    context.signal?.throwIfAborted();
    const args: JsonObject =
      typeof body === "string" ? { command: body } : object(body);
    const cwd = String(context.cwd || params.workspace || process.cwd());
    const [tool, { LocalBashExecutor }] = await Promise.all([
      import("@deepseek-ai/dsh-tool-bash"),
      import("@deepseek-ai/dsh-bash-local"),
    ]);
    // Use DSH's native executor and wrap its actual argv in the existing
    // terminal grant and the current request's platform sandbox.
    class GrantedBash extends LocalBashExecutor {
      override async execute(
        spec: Parameters<InstanceType<typeof LocalBashExecutor>["execute"]>[0],
      ) {
        const commands =
          !context.execution && context.commands
            ? context.commands
            : (await managedCommand(context, spec.workdir)).commands;
        if (!commands.prepare)
          throw new Error("Sandbox command preparation unavailable");
        const argv = [this.program.executable, "-c", spec.command];
        const permit = await commands.prepare(argv, spec.workdir);
        return this.executeArgv(
          args.timeoutMs === undefined ? { ...spec, onExpiry: "none" } : spec,
          permit.argv,
        );
      }
    }
    const result = await invoke<{ exitCode: number | null; timedOut: boolean }>(
      "bash",
      { description: args.command, ...args },
      context.signal,
      cwd,
      {
        subprocess: await subprocess(),
        shellEnv: { collect: () => ({}) },
      },
      (ctx) => {
        const shell = new GrantedBash(ctx, LocalBashExecutor.Config({ cwd }));
        ctx.set("shell", shell);
        tool.apply(
          ctx,
          tool.Config({
            enableRunInBackground: false,
            promoteOnTimeout: false,
          }),
        );
      },
    );
    return ok({
      text: result.render(),
      exitCode: result.value.exitCode,
      timedOut: result.value.timedOut,
    });
  } catch (error) {
    return failure(error);
  }
}

export const create =
  (context: CapabilityContext) =>
  (kind: string, body: unknown, params: JsonObject = {}, request = context) =>
    load(kind, body, params, request);

export const PLUGIN_NAME = "bash";
export const PLUGIN_VERSION = "1.0";
