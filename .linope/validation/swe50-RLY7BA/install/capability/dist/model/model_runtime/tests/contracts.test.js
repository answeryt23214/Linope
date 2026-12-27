import { test } from "node:test";
import assert from "node:assert/strict";
import { request, parts } from "../../model_API/model_interface/provider.js";
import { assemble } from "../assembler.js";
import { turn_from_payload } from "../blocks.js";
import { load_card, context_limit } from "../../catalog.js";
import { declaration_from_card } from "../../model_provider/card_profile.js";
import { build_payload } from "../call_model.js";
import { message_request } from "../model_main.js";
import { read_usage } from "../usage.js";
import { estimate_text_tokens_rough, estimate_image_tokens, estimate_messages_tokens_rough, estimate_tool_tokens_rough, } from "../../model_API/model_paramaters/tokens/tokens.js";
import { parse_context_limit_from_error, parse_available_output_tokens_from_error, get_next_context_probe_tier, recover_missing_context_length, is_output_cap_error, } from "../../model_API/model_paramaters/context_limits/context_limits.js";
import * as messages from "../../model_message/blocks.js";
const transcript = [
    { role: "user_msg", content: "read file" },
    {
        role: "model_msg",
        content: [
            { type: "reasoning", text: "first" },
            { type: "text", text: "reading" },
            {
                type: "tool-call",
                id: "a",
                name: "read",
                arguments: { file_path: "a.ts" },
            },
        ],
    },
    { role: "tool_msg", name: "read", tool_call_id: "a", content: "result" },
];
for (const kind of [
    "openai_chat",
    "openai_response",
    "anthropic",
    "gemini",
])
    test(`${kind} request translates roles, tool calls and tool results`, () => {
        const req = request(kind, {
            model: "local",
            api_key: "test",
            messages: transcript,
            parameters: {
                max_tokens: 500,
                tools: [{ name: "read", parameters: { type: "object" } }],
            },
        }), encoded = JSON.stringify(req.body);
        assert(encoded.includes("read"));
        assert(!encoded.includes("model_msg"));
        assert(!encoded.includes("tool_msg"));
        if (kind === "openai_chat") {
            const assistant = req.body.messages[1];
            assert.equal(assistant.reasoning_content, "first");
            assert.equal(assistant.tool_calls[0].id, "a");
        }
        if (kind === "openai_response") {
            assert.equal(req.body.max_output_tokens, 500);
            assert(encoded.includes("function_call_output"));
        }
        if (kind === "anthropic")
            assert(encoded.includes("tool_use_id"));
        if (kind === "anthropic")
            assert.equal(request(kind, {
                api_key: "test",
                base_url: "https://local.test",
                parameters: { max_tokens: 10 },
                messages: [],
            }).url, "https://local.test/v1/messages");
        if (kind === "gemini")
            assert(encoded.includes("functionCall") &&
                encoded.includes("functionResponse"));
    });
test("provider parsing preserves reasoning, tool ids, usage and finish boundaries", () => {
    const chat = assemble(parts("openai_chat", {
        choices: [
            {
                message: {
                    reasoning_content: "think",
                    content: "reply",
                    tool_calls: [
                        { id: "a", function: { name: "read", arguments: "{}" } },
                    ],
                },
                finish_reason: "tool_calls",
            },
        ],
        usage: { prompt_tokens: 3, completion_tokens: 1 },
    }));
    assert.equal(chat.text(), "reply");
    assert.equal(chat.tool_calls()[0].id, "a");
    assert.equal(chat.usage?.input, 3);
    const anthropic = assemble(parts("anthropic", {
        type: "content_block_start",
        index: 0,
        content_block: { type: "tool_use", id: "b", name: "bash", input: {} },
    }));
    assert.equal(anthropic.tool_calls()[0].name, "bash");
    const response = assemble(parts("openai_response", {
        output: [
            { type: "function_call", call_id: "c", name: "read", arguments: "{}" },
        ],
    }));
    assert.equal(response.tool_calls()[0].id, "c");
    assert.deepEqual(parts("openai_response", {
        type: "response.output_text.done",
        text: "already emitted",
    }), []);
    const gemini = assemble(parts("gemini", {
        candidates: [
            {
                content: {
                    parts: [
                        { functionCall: { id: "g", name: "read", args: { path: "a" } } },
                    ],
                },
            },
        ],
    }));
    assert.equal(gemini.tool_calls()[0].id, "g");
    assert.equal(turn_from_payload(chat.to_payload())?.text(), "reply");
    assert.equal(assemble([{ type: "tool-call", index: 0, arguments: {} }]).tool_calls()
        .length, 0);
});
test("card declarations validate changes and keep permission outside provider request", async () => {
    const card = await load_card("model.openai_chat_model");
    const cfg = await declaration_from_card("model.openai_chat_model", card, [
        ["model", "gpt-4o"],
        ["temperature", "0.2"],
        ["stream", "false"],
        ["permission", "read-only"],
        ["capabilities", "read,find"],
    ]);
    assert.equal(cfg.model, "gpt-4o");
    assert.equal(cfg.call_params.temperature, 0.2);
    assert.deepEqual(cfg.call_params.capabilities, ["read", "find"]);
    await assert.rejects(declaration_from_card("model.openai_chat_model", card, [["unknown", "x"]]));
    const payload = await build_payload(card, {
        ...cfg.call_params,
        api_key: "test",
        messages: [],
        context: [{ role: "system", content: "fixed" }],
    });
    assert.equal(payload.messages.length, 1);
    assert.equal(request("openai_chat", payload).body.permission, undefined);
    assert.equal(request("openai_chat", payload).body.stream, false);
    await assert.rejects(load_card("missing"));
    assert.deepEqual(message_request("text"), {
        messages: [{ role: "user", content: "text" }],
    });
});
test("rough token estimators count ASCII, CJK, images and tool schemas", () => {
    assert.equal(estimate_text_tokens_rough("12345"), 2);
    assert.equal(estimate_text_tokens_rough("中文abc"), 3);
    assert.equal(estimate_image_tokens({
        content: [{ type: "image_url" }, { type: "text" }],
    }), 1500);
    assert(estimate_messages_tokens_rough([{ content: "text" }]) > 0);
    assert(estimate_tool_tokens_rough([
        { name: "read", parameters: { type: "object" } },
    ]) > 0);
    assert.deepEqual(read_usage({ prompt_tokens: 3, output_tokens: true }), {
        input: 3,
    });
    const text = new messages.TextBlock("x"), thinking = new messages.ThinkingBlock("reason");
    assert.notEqual(text.id, thinking.id);
    assert.equal(new messages.ToolCallBlock("a", "read", "{}").state, "pending");
    assert.equal(new messages.ToolResultBlock("a", "read", "ok").state, "running");
});
for (const [text, expected] of [
    ["max_model_len is 65536", 65536],
    ["Maximum model length is 131072", 131072],
    ["context window: 262144", 262144],
    ["Request exceeds 128000 token context", 128000],
    ["context window: 512", null],
])
    test(`context error ${text}`, () => assert.equal(parse_context_limit_from_error(text), expected));
for (const [text, expected] of [
    ["range of max_tokens should be [1, 4096]", 4096],
    ["max_tokens exceeds available_tokens: 2048", 2048],
    ["max_tokens exceeds available tokens 1024", 1024],
    [
        "maximum context length is 10000 (6000 of text input, 1000 of tool input, 4000 in the output)",
        3000,
    ],
])
    test(`output budget ${expected}`, () => assert.equal(parse_available_output_tokens_from_error(text), expected));
test("model context matching prefers longest key and probe tiers decrease strictly", async () => {
    assert.equal(await context_limit("vendor/minimax-m3-latest"), 1000000);
    assert.equal(await context_limit("MINIMAX-legacy"), 204800);
    assert.equal(await context_limit("unknown-provider/model"), 256000);
    assert.equal(get_next_context_probe_tier(256000), 128000);
    assert.equal(get_next_context_probe_tier(8000), null);
    const request = { model: "gpt-4" };
    await recover_missing_context_length(null, request);
    assert.equal(request.context_length, 128000);
    assert(is_output_cap_error("max_tokens should be less than or equal to 4096"));
    assert(!is_output_cap_error("max_tokens is invalid because the prompt is too long"));
});
test("the chat provider preserves tool ids in a mixed continuation", () => {
    const names = ["process_list", "read", "write"];
    const calls = names.map((name, i) => ({
        id: "id" + i,
        type: "function",
        function: {
            name,
            arguments: JSON.stringify(i ? { pid: i, with_model: i === 1 } : {}),
        },
    }));
    const messages = [
        { role: "user", content: "test" },
        { role: "assistant", content: "", tool_calls: calls },
        ...calls.map((c, i) => ({
            role: "tool",
            tool_call_id: c.id,
            content: ["[]", "visible", "结果未回传"][i],
        })),
    ];
    const { body } = request("openai_chat", {
        api_key: "test",
        model: "local",
        messages,
        parameters: {
            tools: names.map((name) => ({
                name,
                description: name,
                parameters: { type: "object" },
            })),
        },
    });
    const sent = body.messages;
    assert.deepEqual(sent.slice(-3).map((m) => m.tool_call_id), ["id0", "id1", "id2"]);
    assert.equal(sent.at(-1)?.content, "结果未回传");
    assert.equal(body.tools.length, 3);
});
test("read_image sends image data only after the matching tool batch", () => {
    const reply = JSON.stringify({
        success: true,
        mediaType: "image/png",
        data: "YWJj",
        width: 1,
    });
    const messages = [
        {
            role: "model_msg",
            content: [
                { type: "tool-call", name: "read_image", id: "a", arguments: {} },
                { type: "tool-call", name: "read", id: "b", arguments: {} },
            ],
        },
        { role: "tool_msg", tool_call_id: "a", content: reply },
        { role: "tool_msg", tool_call_id: "b", content: reply },
    ];
    const send = (m) => request("openai_chat", { model: "local", api_key: "test", messages: m })
        .body.messages;
    const sent = send(messages);
    assert.deepEqual(sent.map((m) => m.role), ["assistant", "tool", "tool", "user"]);
    assert.equal(JSON.parse(String(sent[1].content)).data, undefined);
    assert.equal(sent[2].content, reply);
    assert.match(JSON.stringify(sent[3].content), /data:image\/png;base64,YWJj/);
    assert.equal(send([messages[0], { ...messages[1], content: "结果未回传" }, messages[2]])
        .length, 3);
});
