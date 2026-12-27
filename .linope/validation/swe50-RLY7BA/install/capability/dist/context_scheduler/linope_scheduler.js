import { toolPrompt as localToolPrompt } from "../lp.js";
import { DependencyUnavailable, object, } from "../types.js";
import { turn_from_payload } from "../model/model_runtime/blocks.js";
function content(value) {
    return typeof value === "string" || Array.isArray(value)
        ? value
        : JSON.stringify(value ?? "");
}
function historyMessage(value) {
    const turn = turn_from_payload(value);
    if (!turn)
        throw new TypeError("Invalid model turn in history");
    const calls = turn.tool_calls();
    const message = { role: "assistant", content: turn.text() };
    const reasoning = turn.blocks
        .flatMap((block) => (block.type === "reasoning" ? [block.text] : []))
        .join("\n");
    if (reasoning)
        message.reasoning_content = reasoning;
    if (calls.length)
        message.tool_calls = calls.map((call) => ({
            id: call.id,
            type: "function",
            function: { name: call.name, arguments: JSON.stringify(call.arguments) },
        }));
    return message;
}
/** Preserve the memory reader's order, roles, tool links and multimodal content. */
export function compose_context(question, page = {}, committedOnly = false) {
    const raw = object(page);
    const data = raw.memory ? object(raw.memory) : raw;
    const rows = Array.isArray(data.items) ? data.items.map(object) : [];
    const system = data.system ??
        rows.find((row) => row.real === "system" || row.kind === "system")?.content;
    const messages = [];
    if (system)
        messages.push({ role: "system", content: structuredClone(system) });
    for (const row of rows) {
        if (row.real === "system" || row.kind === "system")
            continue;
        const role = String(row.role ?? row.kind ?? "user");
        const normalized = {
            model: "assistant",
            model_msg: "assistant",
            user_msg: "user",
            tool_msg: "tool",
            system_msg: "system",
            other: "user",
        }[role] ?? role;
        if (!["system", "developer", "user", "assistant", "tool"].includes(normalized))
            throw new TypeError(`Unsupported history role: ${role}`);
        let value = row.content;
        if (normalized === "assistant" && typeof value === "string") {
            try {
                const parsed = JSON.parse(value);
                if (parsed &&
                    typeof parsed === "object" &&
                    "type" in parsed &&
                    parsed.type === "model_turn")
                    value = parsed;
            }
            catch {
                /* Plain assistant text. */
            }
        }
        const source = {
            ...(row.producer ? { producer: row.producer } : {}),
            ...(row.depends_on ? { depends_on: row.depends_on } : {}),
            ...(row.sources ? { sources: row.sources } : {}),
        };
        if (normalized === "assistant" &&
            value &&
            typeof value === "object" &&
            !Array.isArray(value) &&
            "type" in value &&
            value.type === "model_turn")
            messages.push({ ...source, ...historyMessage(value) });
        else if (normalized === "tool" && !row.tool_call_id)
            messages.push({
                ...source,
                role: "user",
                content: `Tool observation:\n${typeof value === "string" ? value : JSON.stringify(value ?? null)}`,
            });
        else
            messages.push({
                ...source,
                role: normalized,
                content: content(value),
                ...(row.tool_calls
                    ? { tool_calls: structuredClone(row.tool_calls) }
                    : {}),
                ...(row.tool_call_id ? { tool_call_id: row.tool_call_id } : {}),
                ...(row.name ? { name: row.name } : {}),
                ...(row.reasoning_content
                    ? { reasoning_content: row.reasoning_content }
                    : {}),
            });
    }
    if (question === undefined)
        return structuredClone(messages);
    const current = content(question);
    const last = messages.at(-1);
    if (committedOnly ||
        last?.role !== "user" ||
        JSON.stringify(last.content) !== JSON.stringify(current))
        messages.push({ role: "user", content: current });
    return structuredClone(messages);
}
async function disclosedPrompt(tool, context) {
    const id = String(tool.id);
    if (context.rpc && tool.instance_id) {
        const response = object(await context.rpc.call("capability.list", { prompt: { id, instance_id: tool.instance_id } }, context.signal));
        const payload = object(response.result ?? response);
        return typeof payload.prompt === "string" ? payload.prompt : "";
    }
    return localToolPrompt(id);
}
// A supplied catalog can narrow the live view, never revive a disabled or exited tool.
async function visibleTools(request, context) {
    const supplied = request.catalog;
    if (supplied !== undefined && !Array.isArray(supplied))
        throw new TypeError("catalog must be an array");
    const selected = supplied?.map(object);
    if (selected?.length === 0)
        return [];
    let rows = selected ?? [];
    if (context.rpc) {
        const response = object(await context.rpc.call("capability.list", {}, context.signal));
        const list = object(response.result ?? response).capabilities;
        if (!Array.isArray(list))
            throw new TypeError("Invalid capability list");
        const allowed = selected &&
            new Set(selected.filter((row) => !row.disabled).map((row) => row.id));
        rows = list.map(object).filter((row) => !allowed || allowed.has(row.id));
    }
    return rows.filter((row) => typeof row.id === "string" &&
        row.id.startsWith("tools.") &&
        !row.disabled &&
        !context.disabled?.[row.id]);
}
async function toolPrompt(rows, disclosed, context) {
    if (disclosed !== undefined && !Array.isArray(disclosed))
        throw new TypeError("disclosed must be an array");
    const expanded = new Set(disclosed);
    const catalog = [], details = [];
    for (const tool of rows) {
        const id = String(tool.id);
        const purpose = String(tool.purpose ?? id)
            .trim()
            .split(/\r?\n|(?<=[。.!?])\s+/, 1)[0];
        catalog.push(`${id}\t${purpose}`);
        if (!expanded.has(id) ||
            tool.ready === false ||
            !Number.isSafeInteger(tool.pid) ||
            Number(tool.pid) < 1)
            continue;
        const prompt = (await disclosedPrompt(tool, context)).trim();
        if (prompt)
            details.push(`pid=${tool.pid} capability=${id}\n${prompt.replaceAll("<pid>", String(tool.pid))}`);
    }
    return catalog.length
        ? [["# Tools", ...catalog].join("\n"), ...details].join("\n\n")
        : "";
}
// Only documented commands have an executable mapping. Prompt text provides
// descriptions, never command names, argv or permissions.
function inferencePrompt(prompt) {
    const sections = prompt.split(/^## 命令说明\s*$/m);
    const [commands = "", ...rules] = (sections[1] ?? "").split(/^(?=## )/m);
    const entries = commands.split(/^### /m).slice(1);
    function describe(title) {
        const entry = entries.find((s) => s.split(/\r?\n/, 1)[0]?.trim() === title);
        return entry?.split("作用：")[1]?.trim() ?? title;
    }
    return { system: [sections[0], ...rules].join("\n").trim(), describe };
}
function modelTools(rows, describe) {
    const pid = {
        type: "integer",
        minimum: 1,
        description: "从 process_list 或启动结果中选择的就绪进程号",
    };
    const with_model = {
        type: "boolean",
        description: "需要查看工具结果并继续任务时填 true。false 不回传实际结果。",
    };
    const commands = [];
    const builtin = (name, title, properties, required = Object.keys(properties)) => commands.push({
        name,
        description: describe(title),
        parameters: {
            type: "object",
            properties,
            required,
            additionalProperties: false,
        },
    });
    builtin("process_list", "process list", {});
    builtin("process_show", "process show <pid>", {
        pid: { ...pid, description: "读取链接中的进程号" },
        selector: {
            type: "string",
            description: "链接中的地址，如 message/3-5 或 result/<引用>",
        },
        version: { type: "integer", minimum: 1, description: "链接中的版本" },
        start: {
            type: "integer",
            minimum: 1,
            description: "正文起始行，从 1 开始",
        },
        end: { type: "integer", minimum: 1, description: "正文结束行，包含该行" },
        offset: {
            type: "integer",
            minimum: 0,
            description: "接续读取时填上次返回的 next_offset",
        },
    }, ["pid", "selector"]);
    builtin("ping", "ping <pid>", { pid });
    const schemas = new Map();
    const caps = [];
    for (const row of rows) {
        if (!Array.isArray(row.parameters) || !row.parameters.length)
            continue;
        caps.push(String(row.id));
        for (const raw of row.parameters) {
            const { name, description, parameters } = object(raw);
            if (typeof name !== "string" ||
                !/^[a-zA-Z0-9_-]{1,64}$/.test(name) ||
                ["ping", "process_list", "process_start", "process_show"].includes(name))
                continue;
            const schema = object(parameters);
            const props = object(schema.properties ?? {});
            if ("pid" in props || "with_model" in props)
                throw new Error("Reserved tool parameter: " + name);
            const previous = schemas.get(name);
            const required = [
                ...new Set([
                    "pid",
                    "with_model",
                    ...(Array.isArray(schema.required) ? schema.required : []),
                ]),
            ];
            const summary = String(row.id) +
                " (" +
                required.slice(2).join(", ") +
                "): " +
                String(description ?? row.purpose);
            schemas.set(name, {
                name,
                description: previous ? previous.description + "\n" + summary : summary,
                parameters: {
                    ...schema,
                    type: "object",
                    properties: {
                        ...object(previous?.parameters.properties ?? {}),
                        ...props,
                        pid,
                        with_model,
                    },
                    required: previous
                        ? required.filter((k) => previous.parameters.required.includes(k))
                        : required,
                },
            });
        }
    }
    if (caps.length)
        builtin("process_start", "process start <capability>", {
            capability: {
                type: "string",
                enum: caps,
                description: rows
                    .filter((r) => caps.includes(String(r.id)))
                    .map((r) => r.id + " " + r.purpose)
                    .join("\n"),
            },
        });
    return [...commands, ...schemas.values()];
}
// Keep a contiguous recent history. Unselected rows remain addressable by their
// versioned references, without copying the omitted text into the request.
function historyWindow(page, limit, mandatory) {
    if (!Array.isArray(page.items) || !(limit > 0))
        return page;
    // Match the kernel's four-character estimate. Reserve room for later tool replies.
    const items = page.items
        .map(object)
        .filter((r) => r.real !== "system" && r.kind !== "system");
    const room = Math.max(0, Math.floor(limit * 4 * 0.7) -
        String(page.system ?? "").length -
        JSON.stringify(mandatory).length);
    let used = 0;
    let from = items.length;
    while (from > 0) {
        let first = from - 1;
        if (items[first].kind === "model" &&
            first > 0 &&
            items[first - 1].kind === "user")
            first--;
        const group = items.slice(first, from);
        const size = group.reduce((n, r) => n + JSON.stringify(r.content ?? "").length + 32, 0);
        if (used + size > room * 0.8 &&
            group.every((r) => object(r._links ?? {}).read))
            break;
        used += size;
        from = first;
    }
    const kept = items.slice(from);
    const links = [];
    let remaining = room - used;
    for (let i = from - 1; i >= 0; i--) {
        const link = object(items[i]._links ?? {}).read;
        if (!link)
            continue;
        const cost = JSON.stringify(link).length + 1;
        if (cost > remaining)
            break;
        links.push(object(link));
        remaining -= cost;
    }
    if (from)
        kept.unshift({
            kind: "user",
            content: JSON.stringify({
                omitted_history: links.reverse(),
                omitted_count: from,
            }),
        });
    return { ...page, items: kept };
}
export async function load(kind, body, params = {}, context = {}) {
    if (!["context", "tool", "message"].includes(kind))
        throw new Error(`Unsupported resource kind: ${kind}`);
    context.signal?.throwIfAborted();
    const request = body && typeof body === "object" && !Array.isArray(body)
        ? object(body)
        : { question: body };
    if (request.operation !== undefined && request.operation !== "query")
        throw new Error(`Unsupported context operation: ${request.operation}`);
    if (request.extra_prompt !== undefined &&
        typeof request.extra_prompt !== "string")
        throw new TypeError("extra_prompt must be a string");
    const tools = await visibleTools(request, context);
    context.signal?.throwIfAborted();
    const prompt = context.systemPrompt ?? "";
    const { system, describe } = inferencePrompt(prompt);
    const offered = params.with_model === true ? modelTools(tools, describe) : [];
    let messages;
    if (request.messages !== undefined) {
        if (!Array.isArray(request.messages))
            throw new TypeError("messages must be an array");
        messages = structuredClone(request.messages.map(object));
        if (request.question !== undefined)
            messages.push({
                role: "user",
                content: structuredClone(content(request.question)),
            });
    }
    else {
        if (!context.memory)
            throw new DependencyUnavailable("memory.read");
        if (params.selector !== undefined &&
            request.selector !== undefined &&
            params.selector !== request.selector)
            throw new Error("History selector conflicts with the authorized query range");
        const selector = params.selector ?? request.selector;
        if (selector !== undefined && typeof selector !== "string")
            throw new TypeError("selector must be a string");
        const page = await context.memory.read(selector);
        context.signal?.throwIfAborted();
        messages = compose_context(request.question, params.with_model === true
            ? historyWindow(object(page), Number(params.context_limit), [
                request.question,
                request.extra_prompt,
                offered,
            ])
            : page, params.committed_history === true);
    }
    if (params.with_model === true && request.messages === undefined && prompt) {
        const first = messages[0];
        if (first?.role === "system" &&
            typeof first.content === "string" &&
            first.content.startsWith(prompt)) {
            first.content = system + first.content.slice(prompt.length);
        }
    }
    const extra = [
        request.extra_prompt,
        params.with_model === true
            ? ""
            : await toolPrompt(tools, request.disclosed, context),
    ]
        .filter(Boolean)
        .join("\n\n");
    if (extra) {
        const first = messages[0];
        if (first?.role === "system" && typeof first.content === "string")
            first.content = [first.content, extra].filter(Boolean).join("\n\n");
        else
            messages.unshift({ role: "system", content: extra });
    }
    return params.with_model === true ? { messages, tools: offered } : messages;
}
