// Only the subprocess lifecycle is process-wide. Never cache a request's
// working directory, file grants, terminal permissions or cancellation token.
let runtime;
export function subprocess() {
    return (runtime ??= Promise.all([
        import("@deepseek-ai/cordis"),
        import("@deepseek-ai/dsh-subprocess-local"),
    ]).then(([{ Context }, { LocalSubprocessRuntime }]) => new LocalSubprocessRuntime(new Context())));
}
// Mount DSH's own tool definitions in a request-local Cordis context. Linope
// owns the model, tool discovery, permissions, process IDs and scheduling.
export async function invoke(name, args, signal, cwd, services, install, agent = {}) {
    signal?.throwIfAborted();
    const { Context } = await import("@deepseek-ai/cordis");
    const ctx = new Context();
    const registry = new Map();
    const bindings = {
        ...services,
        workingDirectory: { ensure: () => cwd },
        tools: {
            register(tool) {
                if (tool.name === name)
                    registry.set(name, tool);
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
    if (!tool)
        throw new Error("DeepSeek Harness did not register " + name);
    const value = await tool.execute(args, {
        signal: signal ?? new AbortController().signal,
        agent,
    });
    return {
        value,
        render: () => tool.output
            .render(args, value)
            .map((b) => b.text)
            .join("\n"),
    };
}
