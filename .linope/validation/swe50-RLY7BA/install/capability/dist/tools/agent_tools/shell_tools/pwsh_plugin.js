import { managedCommand } from "./shell.js";
import { invoke, subprocess } from "../harness.js";
import { schemas } from "../../schema.js";
import { failure, object, ok, } from "../../../types.js";
export const tool_schemas = () => schemas("tools.pwsh");
export async function load(kind, body, params = {}, context = {}) {
    if (kind !== "tool")
        throw new Error(`Unsupported resource kind: ${kind}`);
    try {
        context.signal?.throwIfAborted();
        const args = typeof body === "string" ? { command: body } : object(body);
        const cwd = String(context.cwd || params.workspace || process.cwd());
        const [tool, { PwshLocalExecutor, ENCODING_PREAMBLE }] = await Promise.all([
            import("@deepseek-ai/dsh-tool-pwsh"),
            import("@deepseek-ai/dsh-pwsh-local"),
        ]);
        // Use DSH's native executor and wrap its actual argv in the existing
        // terminal grant and Linope read-only sandbox on every managed request.
        class GrantedPowerShell extends PwshLocalExecutor {
            async execute(spec) {
                const commands = !context.execution && context.commands
                    ? context.commands
                    : (await managedCommand(context, spec.workdir)).commands;
                if (!commands.prepare)
                    throw new Error("Sandbox command preparation unavailable");
                const argv = this.argv(spec);
                // Windows constrained language rejects the .NET encoding constructor.
                // PowerShell 7 already defaults to UTF-8. Keep the command verbatim.
                if (process.platform === "win32" &&
                    context.execution &&
                    argv.at(-1) === ENCODING_PREAMBLE + spec.command)
                    argv[argv.length - 1] = spec.command;
                const permit = await commands.prepare(argv, spec.workdir);
                return this.executeArgv(spec, permit.argv);
            }
        }
        const result = await invoke("pwsh", { description: args.command, ...args }, context.signal, cwd, {
            subprocess: await subprocess(),
            shellEnv: { collect: () => ({}) },
            systemPrompt: {
                section() { },
                getSectionOrder() {
                    return 0;
                },
            },
        }, (ctx) => {
            const shell = new GrantedPowerShell(ctx, PwshLocalExecutor.Config({ cwd }));
            ctx.set("shell", shell);
            tool.apply(ctx, tool.Config({
                enableRunInBackground: false,
                promoteOnTimeout: false,
            }));
        });
        return ok({
            text: result.render(),
            exitCode: result.value.exitCode,
            timedOut: result.value.timedOut,
        });
    }
    catch (error) {
        return failure(error);
    }
}
export const create = (context) => (kind, body, params = {}, request = context) => load(kind, body, params, request);
export const PLUGIN_NAME = "pwsh";
export const PLUGIN_VERSION = "1.0";
