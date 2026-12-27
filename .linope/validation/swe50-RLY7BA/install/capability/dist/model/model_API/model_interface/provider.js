import { BlockAssembler } from "../../model_runtime/assembler.js";
import { read_usage } from "../../model_runtime/usage.js";
import { vendor_role } from "./roles.js";
import { parse_available_output_tokens_from_error, parse_context_limit_from_error, } from "../model_paramaters/context_limits/context_limits.js";
const row = (value) => value && typeof value === "object" && !Array.isArray(value)
    ? value
    : {};
const rows = (value) => Array.isArray(value) ? value.map(row) : [];
const text = (value) => typeof value === "string" ? value : JSON.stringify(value ?? "");
function contentPart(value) {
    const part = row(value);
    if (part.type === "hint")
        return {
            type: "text",
            text: Array.isArray(part.hint)
                ? part.hint.join(" ")
                : String(part.hint ?? ""),
        };
    if (part.type === "data") {
        const source = row(part.source);
        return {
            type: "image_url",
            image_url: {
                url: source.type === "url"
                    ? source.url
                    : `data:${source.media_type || "application/octet-stream"};base64,${source.data || ""}`,
            },
        };
    }
    if (part.type === "thinking")
        return { type: "reasoning", text: part.thinking };
    if (part.type === "tool_call")
        return {
            type: "tool-call",
            id: part.id,
            name: part.name,
            arguments: part.input,
        };
    return value;
}
export function messages(value) {
    const input = Array.isArray(value)
        ? value
        : typeof value === "object" && value !== null
            ? [value]
            : [{ role: "user", content: value ?? "" }];
    const sources = [];
    for (const item of input) {
        const raw = row(item);
        if (raw.role)
            sources.push({
                ...raw,
                content: Array.isArray(raw.content) ? [...raw.content] : raw.content,
            });
        else if (raw.type === "tool_result")
            sources.push({
                role: "tool",
                tool_call_id: raw.id,
                name: raw.name,
                content: raw.output,
            });
        else {
            const last = sources.at(-1);
            if (last?.role === "user" && Array.isArray(last.content))
                last.content.push(contentPart(item));
            else
                sources.push({ role: "user", content: [contentPart(item)] });
        }
    }
    const normalized = sources.map((source) => {
        const content = Array.isArray(source.content)
            ? source.content.map(contentPart)
            : (source.content ?? "");
        const message = { ...source, role: vendor_role(source.role), content };
        if (Array.isArray(message.content) && message.role === "assistant") {
            const content = rows(message.content), tools = content
                .filter((p) => p.type === "tool-call")
                .map((p) => ({
                id: p.id,
                type: "function",
                function: {
                    name: p.name,
                    arguments: typeof p.arguments === "string"
                        ? p.arguments
                        : JSON.stringify(p.arguments ?? {}),
                },
            })), reasoning = content
                .filter((p) => p.type === "reasoning")
                .map((p) => p.text || "")
                .join("");
            const result = {
                ...message,
                content: content
                    .filter((p) => !["tool-call", "reasoning"].includes(String(p.type)))
                    .map((p) => String(p.text || ""))
                    .join("\n"),
            };
            if (tools.length)
                result.tool_calls = tools;
            if (reasoning)
                result.reasoning_content = reasoning;
            return result;
        }
        return message;
    });
    // Tool replies must stay adjacent to their assistant calls. Project actual
    // read_image bytes through the existing multimodal input after the batch.
    const imageCalls = new Set();
    const images = [];
    const output = [];
    for (const [i, message] of normalized.entries()) {
        if (message.role === "assistant") {
            imageCalls.clear();
            for (const call of rows(message.tool_calls))
                if (call.id && row(call.function).name === "read_image")
                    imageCalls.add(call.id);
        }
        if (message.role === "tool" &&
            imageCalls.delete(message.tool_call_id) &&
            typeof message.content === "string" &&
            message.content.startsWith("{")) {
            let image;
            try {
                image = row(JSON.parse(message.content));
            }
            catch {
                image = {};
            }
            const { data, ...metadata } = image;
            if (image.success === true &&
                typeof data === "string" &&
                /^image\/(png|jpeg|webp|gif)$/.test(String(image.mediaType))) {
                message.content = JSON.stringify(metadata);
                images.push({ type: "text", text: "read_image " + message.tool_call_id }, {
                    type: "image_url",
                    image_url: { url: `data:${image.mediaType};base64,${data}` },
                });
            }
        }
        output.push(message);
        if (images.length && normalized[i + 1]?.role !== "tool")
            output.push({ role: "user", content: images.splice(0) });
    }
    return output;
}
function anthropicContent(message) {
    if (message.role === "tool")
        return [
            {
                type: "tool_result",
                tool_use_id: message.tool_call_id,
                content: text(message.content),
            },
        ];
    const parts = Array.isArray(message.content)
        ? rows(message.content).map((part) => {
            if (part.type !== "image_url")
                return part;
            const url = String(row(part.image_url).url ?? ""), match = /^data:([^;]+);base64,(.*)$/s.exec(url);
            return {
                type: "image",
                source: match
                    ? { type: "base64", media_type: match[1], data: match[2] }
                    : { type: "url", url },
            };
        })
        : [{ type: "text", text: text(message.content) }];
    for (const call of rows(message.tool_calls)) {
        const fn = row(call.function);
        parts.push({
            type: "tool_use",
            id: call.id,
            name: fn.name,
            input: typeof fn.arguments === "string"
                ? JSON.parse(fn.arguments)
                : fn.arguments,
        });
    }
    return parts;
}
export function request(kind, payload) {
    const base = String(payload.base_url ||
        {
            openai_chat: "https://api.openai.com/v1",
            openai_response: "https://api.openai.com/v1",
            anthropic: "https://api.anthropic.com/v1",
            gemini: "https://generativelanguage.googleapis.com/v1beta",
        }[kind]).replace(/\/$/, "");
    const params = Object.fromEntries(Object.entries({
        ...row(payload.parameters),
        ...row(payload.extra_body),
        ...row(payload.generate_kwargs),
    }).filter(([, v]) => v != null && v !== "UNSET"));
    if (!rows(params.tools).length) {
        delete params.tools;
        delete params.tool_choice;
    }
    else
        params.tools = rows(params.tools).map((t) => t.function ? t : { type: "function", function: t });
    if (!params.tool_choice || params.tool_choice === "UNSET")
        delete params.tool_choice;
    if (params.thinking_enable !== true)
        delete params.reasoning_effort;
    delete params.thinking_enable;
    if (params.parallel_tool_calls !== false)
        delete params.parallel_tool_calls;
    if (params.voice) {
        if (kind === "openai_chat") {
            params.modalities = ["text", "audio"];
            params.audio = { voice: params.voice, format: "pcm16" };
        }
        delete params.voice;
    }
    const all = messages(payload.messages), headers = { "content-type": "application/json" };
    if (kind === "anthropic") {
        headers["x-api-key"] = String(payload.api_key);
        headers["anthropic-version"] = "2023-06-01";
        const system = all
            .filter((m) => m.role === "system")
            .map((m) => text(m.content))
            .join("\n");
        const tools = rows(params.tools).map((tool) => {
            const f = row(tool.function ?? tool);
            return {
                name: f.name,
                description: f.description,
                input_schema: f.parameters ?? f.input_schema,
            };
        });
        if (!Number.isFinite(Number(params.max_tokens)) ||
            Number(params.max_tokens) <= 0)
            throw new Error("Anthropic requires max_tokens");
        return {
            url: `${base.endsWith("/v1") ? base : base + "/v1"}/messages`,
            headers,
            body: {
                model: payload.model,
                ...params,
                system,
                messages: all
                    .filter((m) => m.role !== "system")
                    .map((m) => ({
                    role: m.role === "assistant" ? "assistant" : "user",
                    content: anthropicContent(m),
                })),
                ...(tools.length ? { tools } : {}),
                stream: payload.stream === true,
            },
        };
    }
    if (kind === "gemini") {
        const contents = all
            .filter((m) => m.role !== "system")
            .map((message) => ({
            role: message.role === "assistant" ? "model" : "user",
            parts: message.role === "tool"
                ? [
                    {
                        functionResponse: {
                            name: message.name ?? message.tool_call_id,
                            response: { output: message.content },
                        },
                    },
                ]
                : [
                    ...(Array.isArray(message.content)
                        ? rows(message.content).map((part) => {
                            const url = String(row(part.image_url).url ?? ""), match = /^data:([^;]+);base64,(.*)$/s.exec(url);
                            return match
                                ? { inlineData: { mimeType: match[1], data: match[2] } }
                                : { text: String(part.text ?? "") };
                        })
                        : [{ text: text(message.content) }]),
                    ...rows(message.tool_calls).map((c) => {
                        const f = row(c.function);
                        return {
                            functionCall: {
                                id: c.id,
                                name: f.name,
                                args: typeof f.arguments === "string"
                                    ? JSON.parse(f.arguments)
                                    : f.arguments,
                            },
                        };
                    }),
                ],
        }));
        const config = {};
        for (const [key, value] of Object.entries(params))
            config[{ max_tokens: "maxOutputTokens", top_p: "topP" }[key] ?? key] = value;
        delete config.tools;
        delete config.tool_choice;
        delete config.parallel_tool_calls;
        delete config.reasoning_effort;
        return {
            url: `${base}/models/${encodeURIComponent(String(payload.model))}:${payload.stream === true ? "streamGenerateContent?alt=sse&" : "generateContent?"}key=${encodeURIComponent(String(payload.api_key))}`,
            headers,
            body: {
                contents: payload.contents ?? contents,
                generationConfig: config,
                ...(all.some((m) => m.role === "system")
                    ? {
                        systemInstruction: {
                            parts: all
                                .filter((m) => m.role === "system")
                                .map((m) => ({ text: text(m.content) })),
                        },
                    }
                    : {}),
                ...(params.tools
                    ? {
                        tools: [
                            {
                                functionDeclarations: rows(params.tools).map((t) => {
                                    const f = row(t.function ?? t);
                                    return {
                                        name: f.name,
                                        description: f.description,
                                        parameters: f.parameters,
                                    };
                                }),
                            },
                        ],
                    }
                    : {}),
            },
        };
    }
    headers.authorization = `Bearer ${payload.api_key}`;
    if (payload.organization)
        headers["openai-organization"] = String(payload.organization);
    if (kind === "openai_response") {
        const tools = rows(params.tools).map((tool) => ({
            type: "function",
            ...row(tool.function ?? tool),
        }));
        const input = payload.input_items ??
            all.flatMap((message) => {
                if (message.role === "tool")
                    return [
                        {
                            type: "function_call_output",
                            call_id: message.tool_call_id,
                            output: text(message.content),
                        },
                    ];
                const calls = rows(message.tool_calls).map((c) => ({
                    type: "function_call",
                    call_id: c.id,
                    ...row(c.function),
                }));
                const content = Array.isArray(message.content)
                    ? rows(message.content).map((p) => p.type === "image_url"
                        ? { type: "input_image", image_url: row(p.image_url).url }
                        : {
                            type: message.role === "assistant"
                                ? "output_text"
                                : "input_text",
                            text: p.text,
                        })
                    : message.content;
                return [
                    ...(content ? [{ role: message.role, content }] : []),
                    ...calls,
                ];
            });
        const body = {
            ...params,
            model: payload.model,
            input,
            stream: payload.stream === true,
            ...(tools.length ? { tools } : {}),
        };
        if (body.max_tokens !== undefined) {
            body.max_output_tokens = body.max_tokens;
            delete body.max_tokens;
        }
        if (body.reasoning_effort) {
            body.reasoning = { effort: body.reasoning_effort };
            delete body.reasoning_effort;
        }
        return { url: `${base}/responses`, headers, body };
    }
    if (params.max_tokens !== undefined) {
        params.max_completion_tokens = params.max_tokens;
        delete params.max_tokens;
    }
    return {
        url: `${base}/chat/completions`,
        headers,
        body: {
            ...params,
            model: payload.model,
            messages: all,
            stream: payload.stream === true,
            ...(payload.stream === true
                ? { stream_options: { include_usage: true } }
                : {}),
        },
    };
}
export function parts(kind, value) {
    const data = row(value), out = [];
    const addText = (value, reasoning = false) => {
        if (value)
            out.push({
                type: reasoning ? "reasoning-delta" : "text-delta",
                text: String(value),
            });
    };
    const addCall = (call, index, delta = false) => {
        const fn = row(call.function ?? call);
        out.push({
            type: delta ? "tool-call-delta" : "tool-call",
            index,
            id: call.call_id ?? call.id ?? "",
            name: fn.name ?? "",
            arguments: fn.arguments ?? fn.input ?? fn.args ?? "",
        });
    };
    const usage = read_usage(data.usage ??
        data.usageMetadata ??
        row(data.message).usage ??
        row(data.response).usage);
    if (usage)
        out.push({ type: "usage", usage });
    if (kind === "openai_chat")
        for (const choice of rows(data.choices)) {
            const delta = row(choice.delta ?? choice.message);
            addText(delta.reasoning_content ?? delta.reasoning, true);
            if (typeof delta.content === "string")
                addText(delta.content);
            else
                rows(delta.content).forEach((p) => addText(p.text));
            rows(delta.tool_calls).forEach((call, i) => addCall(call, Number(call.index ?? i), Boolean(choice.delta)));
            if (choice.finish_reason)
                out.push({ type: "finish", finish_reason: choice.finish_reason });
        }
    if (kind === "openai_response") {
        if (data.type === "response.output_text.delta")
            addText(data.delta);
        else if (String(data.type).includes("reasoning") &&
            String(data.type).endsWith(".delta"))
            addText(data.delta, true);
        else if (data.type === "response.output_item.added" &&
            row(data.item).type === "function_call")
            addCall(row(data.item), Number(data.output_index ?? 0));
        else if (data.type === "response.function_call_arguments.delta")
            out.push({
                type: "tool-call-delta",
                index: Number(data.output_index ?? 0),
                arguments: data.delta,
            });
        else if (data.type === "response.completed" ||
            data.type === "response.incomplete")
            out.push({
                type: "finish",
                finish_reason: data.type === "response.incomplete" ? "length" : "stop",
            });
        else if (!data.type || data.object === "response")
            for (const item of rows(data.output)) {
                if (item.type === "function_call")
                    addCall(item, out.length);
                else
                    rows(item.content).forEach((part) => addText(part.text, item.type === "reasoning"));
            }
    }
    if (kind === "anthropic") {
        const block = row(data.content_block), delta = row(data.delta);
        if (data.type === "content_block_start" && block.type === "tool_use")
            addCall({
                ...block,
                arguments: Object.keys(row(block.input)).length ? block.input : "",
            }, Number(data.index ?? 0));
        if (delta.type === "text_delta")
            addText(delta.text);
        if (delta.type === "thinking_delta")
            addText(delta.thinking, true);
        if (delta.type === "input_json_delta")
            out.push({
                type: "tool-call-delta",
                index: Number(data.index ?? 0),
                arguments: delta.partial_json,
            });
        if (delta.stop_reason)
            out.push({
                type: "finish",
                finish_reason: delta.stop_reason === "max_tokens" ? "length" : delta.stop_reason,
            });
        rows(data.content).forEach((part, i) => {
            if (part.type === "tool_use")
                addCall(part, i);
            else
                addText(part.text ?? part.thinking, part.type === "thinking");
        });
        if (data.stop_reason)
            out.push({
                type: "finish",
                finish_reason: data.stop_reason === "max_tokens" ? "length" : data.stop_reason,
            });
    }
    if (kind === "gemini")
        for (const candidate of rows(data.candidates)) {
            rows(row(candidate.content).parts).forEach((part, i) => {
                addText(part.text, Boolean(part.thought));
                if (part.functionCall)
                    addCall(row(part.functionCall), i);
            });
            if (candidate.finishReason)
                out.push({
                    type: "finish",
                    finish_reason: candidate.finishReason === "MAX_TOKENS" ? "length" : "stop",
                });
        }
    if (data.error)
        throw new Error(text(data.error));
    return out;
}
async function* events(response) {
    if (!response.body)
        throw new Error("Model returned an empty stream");
    const decoder = new TextDecoder();
    let buffer = "";
    for await (const chunk of response.body) {
        buffer += decoder.decode(chunk, { stream: true });
        let boundary;
        while ((boundary = /\r?\n\r?\n/.exec(buffer)) !== null) {
            const end = boundary.index, frame = buffer.slice(0, end);
            buffer = buffer.slice(end + boundary[0].length);
            const data = frame
                .split(/\r?\n/)
                .filter((line) => line.startsWith("data:"))
                .map((line) => line.slice(5).trimStart())
                .join("\n");
            if (data && data !== "[DONE]")
                yield JSON.parse(data);
        }
    }
    buffer += decoder.decode();
    const last = buffer.trim();
    if (last.startsWith("data:") && last.slice(5).trim() !== "[DONE]")
        yield JSON.parse(last.slice(5));
}
export async function callProvider(kind, payload, context = {}) {
    const req = request(kind, payload), assembler = new BlockAssembler();
    const signal = context.signal
        ? AbortSignal.any([context.signal, AbortSignal.timeout(300_000)])
        : AbortSignal.timeout(300_000);
    let response;
    for (let attempt = 0; attempt < 4; attempt++) {
        response = await fetch(req.url, {
            method: "POST",
            headers: req.headers,
            body: JSON.stringify(req.body),
            signal,
        });
        if (response.ok)
            break;
        const detail = await response.text();
        const bad = /[Uu]nsupported (?:parameter|argument)[:\s]*['"]([^'"]+)['"]/.exec(detail)?.[1];
        if (response.status === 400 && bad && bad in req.body && attempt < 3) {
            delete req.body[bad];
            continue;
        }
        if (response.status === 400 && attempt < 3) {
            const available = parse_available_output_tokens_from_error(detail), limit = parse_context_limit_from_error(detail), key = kind === "openai_response"
                ? "max_output_tokens"
                : kind === "openai_chat"
                    ? "max_completion_tokens"
                    : "max_tokens";
            if (available && Number(req.body[key]) > available) {
                req.body[key] = available;
                continue;
            }
            if (limit && Number(req.body[key]) > limit) {
                req.body[key] = Math.max(1, Math.floor(limit / 4));
                continue;
            }
        }
        throw new Error(`Model HTTP ${response.status}: ${detail.slice(0, 1000)}`);
    }
    if (!response?.ok)
        throw new Error("Model request failed");
    let previousResponseDelta;
    const consume = (value) => {
        const data = row(value);
        if (kind === "openai_response" &&
            data.type === "response.output_text.delta") {
            if (data.delta === previousResponseDelta)
                return;
            previousResponseDelta = data.delta;
        }
        for (const part of parts(kind, value)) {
            assembler.push(part);
            if (part.type === "text-delta" || part.type === "reasoning-delta")
                context.progress?.({
                    kind: part.type === "text-delta"
                        ? "model.delta"
                        : "model.reasoning.delta",
                    text: part.text,
                });
        }
    };
    if (response.headers.get("content-type")?.includes("text/event-stream"))
        for await (const frame of events(response))
            consume(frame);
    else
        consume(await response.json());
    return assembler.finish();
}
