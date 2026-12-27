import { randomUUID } from "node:crypto";
import { unwrap } from "./protocol.js";
import { bindExecution } from "./context.js";
// Only the completed, current turn can propose one command. Never parse history.
function proposal(turn) {
    const reply = turn;
    if (reply?.type !== "model_turn" ||
        reply.finish_reason !== "stop" ||
        !Array.isArray(reply.blocks) ||
        reply.blocks.length !== 1)
        return;
    const block = reply.blocks[0];
    if (block?.type !== "text" || typeof block.text !== "string")
        return;
    const text = block.text.trim();
    if (text === "process start tools.write")
        return { text };
    const match = /^load tool ([1-9]\d*) -- (\{.*\})$/u.exec(text);
    if (!match)
        return;
    try {
        const body = JSON.parse(match[2]);
        if (Object.keys(body).length === 2 &&
            typeof body.file_path === "string" &&
            body.file_path &&
            typeof body.content === "string")
            return { text, pid: Number(match[1]), body };
    }
    catch {
        /* Incomplete output stays ordinary text. */
    }
}
export function bindDependencies(client, bound, signal) {
    const execution = bindExecution({
        pid: bound.pid,
        instanceId: bound.instanceId,
        taskId: bound.taskId,
        requestId: bound.requestId,
        kernelEpoch: bound.kernelEpoch,
    });
    const call = (method, params) => {
        signal?.throwIfAborted();
        if (bound.deadlineMs === undefined)
            return client.call(method, params);
        const remaining = bound.deadlineMs - Date.now();
        if (remaining <= 0)
            throw new Error("Request expired");
        return client.call(method, params, remaining);
    };
    const operate = (alias, operation, args, purpose) => {
        signal?.throwIfAborted();
        const grant = bound.handles[alias];
        if (!grant || !grant.operations.includes(operation)) {
            throw new Error(`Operation is not authorized: ${operation}`);
        }
        return call("resource.operate", {
            request_id: bound.requestId,
            handle: grant.handle,
            operation,
            arguments: args,
            // Only traversal within a search is internal. The search request and
            // its result stay in history. Each lookup still uses the same grant.
            ...(purpose === "search" &&
                alias === "workspace" &&
                ["stat", "list", "read"].includes(operation)
                ? { control: true }
                : {}),
        });
    };
    const runModel = async (body) => {
        let turn = await operate("model", "call", { body });
        const allows = (kind, op) => Object.values(bound.handles).some((g) => g.kind === kind && g.operations.includes(op));
        if (!allows("tool", "call"))
            return turn;
        let command = proposal(turn);
        if (!command)
            return turn;
        const modelRequest = randomUUID();
        const submit = (text, instance) => call("command.execute", {
            text,
            request_id: modelRequest + (instance ? "_write" : "_start"),
            parent_request_id: bound.requestId,
            expected_epoch: bound.kernelEpoch,
            expected_instance_id: instance,
        });
        let writer;
        if (!command.pid) {
            if (!allows("process", "start") || !Array.isArray(body.messages))
                return turn;
            const started = (await submit(command.text));
            writer = started.processes[0];
            if (!writer || writer.capability !== "tools.write")
                throw new Error("No active writer");
            turn = await operate("model", "call", {
                body: {
                    ...body,
                    messages: [
                        ...body.messages,
                        { role: "assistant", content: command.text },
                        { role: "user", content: "tools.write pid=" + writer.pid },
                    ],
                },
            });
            command = proposal(turn);
            if (!command?.pid)
                return turn;
            if (command.pid !== writer.pid)
                throw new Error("Wrong writer PID");
        }
        else {
            writer = (await call("process.resolve", {
                pid: command.pid,
                body: command.body,
            }));
        }
        if (writer.capability !== "tools.write" || !writer.instance_id)
            throw new Error("Wrong writer instance");
        return submit(command.text, writer.instance_id);
    };
    return {
        cwd: bound.workspace,
        systemPrompt: bound.prompt,
        progress: (notice) => {
            if (notice.kind === "diagnostic") {
                client.notifyDiagnostic({
                    request_id: bound.requestId,
                    notice,
                });
                return;
            }
            client.notify("process.progress", {
                request_id: bound.requestId,
                notice,
            });
        },
        owner: { pid: bound.pid, instanceId: bound.instanceId },
        execution,
        reads: [],
        outputs: [],
        signal,
        files: {
            resolve: async () => {
                throw new Error("A resolved path is not authorization");
            },
            read: async (path, _base, purpose) => {
                const value = (await operate("workspace", "read", { path }, purpose));
                return String(value.text ?? "");
            },
            write: async (path, data) => {
                await operate("workspace", "write", { path, text: data });
            },
            list: async (path, _base, purpose) => {
                const value = (await operate("workspace", "list", { path }, purpose));
                return value.entries ?? [];
            },
            stat: (path, _base, purpose) => operate("workspace", "stat", { path }, purpose),
            mkdir: async (path) => {
                await operate("workspace", "mkdir", { path });
            },
        },
        secrets: {
            resolve: async (name) => {
                const value = (await operate("secrets", "resolve", { name }));
                return String(value.value ?? "");
            },
        },
        memory: {
            read: async (selector) => {
                const page = await operate("memory", "read", {
                    selector: selector ?? "",
                });
                const memory = page;
                const system = [bound.prompt, memory.system]
                    .filter((part) => typeof part === "string" && part.length > 0)
                    .join("\n\n");
                return { ...memory, system };
            },
        },
        model: bound.handles.model ? { run: runModel } : undefined,
        rpc: {
            call: async (method, params, callSignal) => {
                callSignal?.throwIfAborted();
                const result = await call(method, {
                    ...params,
                    request_id: bound.requestId,
                });
                callSignal?.throwIfAborted();
                return {
                    jsonrpc: "2.0",
                    result,
                    producer: {
                        kind: "plugin",
                        capability: String(params.capability ?? bound.instanceId),
                        instance_id: bound.instanceId,
                        request_id: bound.requestId,
                    },
                    depends_on: params.capability
                        ? [{ kind: "plugin", capability: String(params.capability) }]
                        : [],
                };
            },
        },
        tools: {
            list: () => structuredClone(bound.tools ?? []),
            call: async (name, body, callSignal) => {
                callSignal?.throwIfAborted();
                const result = unwrap(await operate("tools", "call", { name, body }));
                callSignal?.throwIfAborted();
                return {
                    jsonrpc: "2.0",
                    result,
                    tool_call_id: body.tool_call_id,
                    producer: {
                        kind: "plugin",
                        capability: name,
                        request_id: bound.requestId,
                    },
                    depends_on: [{ kind: "plugin", capability: name }],
                };
            },
        },
        askUser: async (questions) => {
            const asked = (await call("kernel.ask", {
                questions,
                request_id: bound.requestId,
            }));
            for (;;) {
                signal?.throwIfAborted();
                const polled = (await call("kernel.pollAnswer", {
                    id: asked.id,
                }));
                if (polled.ready)
                    return { answers: polled.value?.answers ?? [] };
                await new Promise((resolve) => setTimeout(resolve, 30));
            }
        },
        terminal: {
            call: (action, body) => operate("terminal", action.replace("terminal_", ""), body),
        },
    };
}
