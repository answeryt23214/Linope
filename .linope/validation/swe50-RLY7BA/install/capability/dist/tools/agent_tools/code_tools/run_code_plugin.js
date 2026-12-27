import ts from "typescript";
import { CodemodeSandbox } from "@earendil-works/pi-codemode";
import { DependencyUnavailable, object, failure, ok, } from "../../../types.js";
import { schemas } from "../../schema.js";
export const tool_schemas = () => schemas("tools.run_code");
export async function run_code(body, context = {}) {
    const code = body.code, timeoutMs = Number(body.timeoutMs ?? 60000);
    if (typeof code !== "string" || !code.trim())
        throw new TypeError("invalid code: expected a non-empty string");
    if (typeof body.description !== "string" || !body.description.trim())
        throw new TypeError("invalid description: expected a non-empty string");
    if (!Number.isFinite(timeoutMs) || timeoutMs <= 0)
        throw new Error("invalid timeoutMs: expected a positive number");
    const compilation = ts.transpileModule(code, {
        compilerOptions: {
            target: ts.ScriptTarget.ES2022,
            module: ts.ModuleKind.None,
        },
        reportDiagnostics: true,
    });
    const diagnostics = compilation.diagnostics?.filter((d) => d.category === ts.DiagnosticCategory.Error);
    if (diagnostics?.length)
        throw new Error(ts.flattenDiagnosticMessageText(diagnostics[0].messageText, "\n"));
    const tools = context.tools;
    const sandbox = new CodemodeSandbox({
        timeoutMs,
        tools: (tools?.list() || [])
            .filter((t) => t.name !== "run_code" && !t.name.startsWith("_"))
            .map((t) => ({
            name: t.name,
            description: t.description,
            inputSchema: {
                ...t.parameters,
                properties: {
                    ...object(t.parameters.properties ?? {}),
                    pid: { type: "integer", minimum: 1 },
                },
                required: [
                    "pid",
                    ...(Array.isArray(t.parameters.required)
                        ? t.parameters.required
                        : []),
                ],
            },
            execute: async (args, { signal }) => {
                if (!tools)
                    throw new DependencyUnavailable("tools.call");
                const { pid, ...body } = object(args);
                if (typeof pid !== "number" || !Number.isSafeInteger(pid) || pid < 1)
                    throw new Error("Missing or invalid tool PID");
                const result = await tools.call(pid, t.name, body, signal);
                if (typeof result === "string")
                    try {
                        return JSON.parse(result);
                    }
                    catch {
                        return result;
                    }
                return result;
            },
        })),
    });
    try {
        const result = await sandbox.execute(compilation.outputText, {
            signal: context.signal,
        });
        const logs = result.output
            .filter((item) => item.type === "text")
            .map((item) => item.text);
        return result.ok
            ? ok({ logs, result: result.value ?? null })
            : JSON.stringify({
                success: false,
                error: result.error.message,
                kind: result.error.kind,
                logs,
            });
    }
    finally {
        await sandbox.close();
    }
}
export async function load(kind, body, _params = {}, context = {}) {
    if (kind !== "tool")
        throw new Error(`Unsupported resource kind: ${kind}`);
    try {
        return await run_code(object(body), context);
    }
    catch (error) {
        return failure(error);
    }
}
export const PLUGIN_NAME = "run_code";
export const PLUGIN_VERSION = "1.0";
