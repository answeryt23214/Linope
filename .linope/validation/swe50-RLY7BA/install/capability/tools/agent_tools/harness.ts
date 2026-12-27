import type { Context } from "@deepseek-ai/cordis";
import type { LocalSubprocessRuntime } from "@deepseek-ai/dsh-subprocess-local";
import type { JsonObject } from "../../types.js";

// Only the subprocess lifecycle is process-wide. Never cache a request's
// working directory, file grants, terminal permissions or cancellation token.
let runtime: Promise<LocalSubprocessRuntime> | undefined;
export function subprocess() {
  return (runtime ??= Promise.all([
    import("@deepseek-ai/cordis"),
    import("@deepseek-ai/dsh-subprocess-local"),
  ]).then(
    ([{ Context }, { LocalSubprocessRuntime }]) =>
      new LocalSubprocessRuntime(new Context()),
  ));
}

type RegisteredTool<T> = {
  name: string;
  execute(
    args: JsonObject,
    exec: { agent: object; signal: AbortSignal },
  ): Promise<T>;
  output: { render(args: JsonObject, result: T): { text: string }[] };
};

// Mount DSH's own tool definitions in a request-local Cordis context. Linope
// owns the model, tool discovery, permissions, process IDs and scheduling.
export async function invoke<T>(
  name:
    | "read"
    | "edit"
    | "apply_patch"
    | "grep"
    | "pwsh"
    | "glob"
    | "read_image"
    | "str_replace_editor"
    | "write",
  args: JsonObject,
  signal: AbortSignal | undefined,
  cwd: string,
  services: Record<string, unknown>,
  install: (ctx: Context) => void | Promise<void>,
  agent: object = {},
) {
  signal?.throwIfAborted();
  const { Context } = await import("@deepseek-ai/cordis");
  const ctx = new Context();
  const registry = new Map<string, RegisteredTool<T>>();
  const bindings = {
    ...services,
    workingDirectory: { ensure: () => cwd },
    tools: {
      register(tool: RegisteredTool<T>) {
        if (tool.name === name) registry.set(name, tool);
        return () => registry.delete(tool.name);
      },
    },
  };
  for (const [key, service] of Object.entries(bindings)) {
    ctx.provide(key);
    ctx.set(key, service);
  }
  await install(ctx);
  const tool = registry.get(name);
  if (!tool) throw new Error("DeepSeek Harness did not register " + name);
  const value = await tool.execute(args, {
    signal: signal ?? new AbortController().signal,
    agent,
  });
  return {
    value,
    render: () =>
      tool.output
        .render(args, value)
        .map((b) => b.text)
        .join("\n"),
  };
}
