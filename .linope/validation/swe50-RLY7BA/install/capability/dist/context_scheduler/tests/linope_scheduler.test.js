import assert from "node:assert/strict";
import test from "node:test";
import { createCapability } from "../../index.js";
import { compose_context, load, } from "../linope_scheduler.js";
const catalog = [
    {
        id: "tools.read",
        purpose: "读取文件。 Only one sentence.",
        pid: 12,
        ready: true,
    },
    { id: "tools.write", purpose: "写入文件", pid: 13, ready: true },
];
const turn = (blocks, finish_reason = "stop") => ({
    type: "model_turn",
    blocks,
    finish_reason,
});
test("context retains older repeated questions and normalizes model history", () => {
    const page = {
        system: "rules",
        items: [
            { real: "system", content: "rules" },
            { kind: "user", content: "again" },
            { kind: "model", content: "previous answer" },
            { kind: "user", content: "again" },
        ],
    };
    assert.deepEqual(compose_context("again", page), [
        { role: "system", content: "rules" },
        { role: "user", content: "again" },
        { role: "assistant", content: "previous answer" },
        { role: "user", content: "again" },
    ]);
    assert.equal(compose_context("new", page).at(-1)?.content, "new");
});
test("context preserves tool correlation and image content", () => {
    const image = [
        { type: "image_url", image_url: { url: "https://example.test/image" } },
    ];
    const messages = compose_context(image, {
        items: [
            {
                kind: "model",
                content: JSON.stringify(turn([
                    {
                        type: "tool-call",
                        id: "a",
                        name: "read",
                        arguments: { path: "a" },
                    },
                ])),
            },
            { kind: "tool", name: "read", tool_call_id: "a", content: "file" },
        ],
    });
    assert.equal(messages[0].tool_calls[0].id, "a");
    assert.equal(messages[1].tool_call_id, "a");
    assert.deepEqual(messages[2].content, image);
    messages[2].content.push("changed");
    assert.equal(image.length, 1);
});
test("native task and unlinked artifact rows remain usable context", () => {
    assert.deepEqual(compose_context("question", {
        items: [
            { kind: "other", content: "task notes" },
            { kind: "tool", name: "chat", content: "saved observation" },
        ],
    }), [
        { role: "user", content: "task notes" },
        { role: "user", content: "Tool observation:\nsaved observation" },
        { role: "user", content: "question" },
    ]);
});
test("both aliases only read the requested range and return inert messages", async () => {
    const history = [
        { kind: "user", content: "outside" },
        { kind: "model", content: "process start tools.read" },
        {
            kind: "tool",
            content: "result",
            tool_call_id: "c",
            producer: { capability: "tools.read" },
        },
        { kind: "user", content: "load tool 12 -- {}" },
        { kind: "user", content: "outside" },
    ];
    for (const alias of [
        "context_scheduler",
        "context_scheduler.linope_scheduler",
    ]) {
        const calls = [];
        const context = {
            memory: {
                read: async (selector) => {
                    calls.push(String(selector));
                    return { system: "base", items: history.slice(1, 4) };
                },
            },
            model: { run: async () => assert.fail("unexpected inference") },
            tools: {
                list: () => assert.fail("unexpected tool list"),
                call: async () => assert.fail("unexpected execution"),
            },
        };
        const cap = createCapability(alias, context);
        const messages = (await cap.load("tool", { question: "load tool 12 -- {}", extra_prompt: "one request" }, {
            selector: "chat/message/2-4",
            committed_history: true,
        }));
        assert.deepEqual(calls, ["chat/message/2-4"]);
        assert.deepEqual(messages.map((m) => m.content), [
            "base\n\none request",
            "process start tools.read",
            "result",
            "load tool 12 -- {}",
            "load tool 12 -- {}",
        ]);
        assert.deepEqual(messages[2].producer, history[2].producer);
        assert.equal(messages[2].tool_call_id, "c");
        const next = (await cap.load("message", "next"));
        assert.equal(next[0].content, "base");
    }
});
test("explicit messages bypass memory, preserve input and do not trigger a command", async () => {
    const messages = [
        { role: "system", content: "base" },
        { role: "assistant", content: "process start tools.read" },
    ];
    const result = await load("context", { operation: "query", messages, extra_prompt: "rules", catalog }, {}, {
        memory: { read: async () => assert.fail("unexpected memory read") },
    });
    assert.equal(messages[0].content, "base");
    assert.equal(result[0].content, "base\n\nrules\n\n# Tools\ntools.read\t读取文件。\ntools.write\t写入文件");
    assert.deepEqual(result[1], messages[1]);
    assert.doesNotMatch(JSON.stringify(result), /file_path|pid=/);
});
test("request disclosure intersects live tools and does not survive exit or disabling", async () => {
    let entries = catalog;
    const ctx = {
        rpc: {
            call: async (method) => {
                assert.equal(method, "capability.list");
                return { result: { capabilities: entries } };
            },
        },
    };
    const request = {
        messages: [],
        catalog: [catalog[0]],
        disclosed: ["tools.read", "tools.write"],
    };
    const query = async () => String((await load("context", request, {}, ctx))[0]?.content ?? "");
    const first = await query();
    assert.match(first, /load tool 12 --/);
    assert.match(first, /file_path/);
    assert.doesNotMatch(first, /tools.write/);
    for (const status of [{ pid: null }, { ready: false }, { disabled: true }]) {
        entries = [{ ...catalog[0], ...status }];
        assert.doesNotMatch(await query(), /file_path|pid=/);
    }
    entries = [];
    assert.equal(await query(), "");
    assert.deepEqual(await load("context", { ...request, catalog: [] }, {}, ctx), []);
});
test("same input in parallel can have different ranges and disclosure sets", async () => {
    const context = {
        memory: {
            read: async (selector) => ({
                items: [{ role: "user", content: selector }],
            }),
        },
    };
    const [a, b] = await Promise.all(["read", "write"].map((name) => load("message", {
        question: "same",
        catalog,
        disclosed: ["tools." + name],
        extra_prompt: "only-" + name,
    }, { selector: name }, context)));
    assert.match(String(a[0].content), /load tool 12 --/);
    assert.doesNotMatch(String(a[0].content), /only-write|pid=13/);
    assert.match(String(b[0].content), /load tool 13 --/);
    assert.doesNotMatch(String(b[0].content), /only-read|pid=12/);
    assert.equal(a[1].content, "read");
    assert.equal(b[1].content, "write");
});
test("legacy actions, invalid fields and cancelled reads fail explicitly", async () => {
    for (const operation of ["start", "advance"])
        await assert.rejects(load("context", { operation, messages: [] }), /Unsupported context operation/);
    await assert.rejects(load("tool", "question"), /memory.read/);
    await assert.rejects(load("context", { messages: [], disclosed: "read" }), /disclosed/);
    const controller = new AbortController();
    await assert.rejects(load("message", "question", {}, {
        signal: controller.signal,
        memory: {
            read: async () => {
                controller.abort();
                return {};
            },
        },
    }), /abort/i);
});
test("a request cannot replace the selector supplied at delivery", async () => {
    await assert.rejects(load("tool", { selector: "" }, { selector: "chat/message/2-4" }, {
        memory: { read: async () => assert.fail("unexpected memory read") },
    }), /selector conflicts/);
});
test("scheduler aliases declare private memory and scoped tool operations", async () => {
    const { descriptor } = await import("../../lp.js");
    for (const id of [
        "context_scheduler",
        "context_scheduler.linope_scheduler",
    ]) {
        const process = descriptor(id);
        assert.deepEqual(process.tools ?? [], []);
        assert.deepEqual(process.resources.map((r) => [r.kind, r.operations]), [
            ["memory", ["read", "append"]],
            ["process", ["start"]],
            ["tool", ["discover", "call"]],
        ]);
    }
});
test("model inputs separate trusted command descriptions from history and LP arguments", async () => {
    const prompt = "# Identity\nGeneral rules\n## 命令说明\n### process list\n作用：展示授权进程\n## 规则\nChoose a PID";
    const files = {
        id: "tools.read",
        pid: 8,
        ready: true,
        parameters: [
            {
                name: "read",
                description: "read a file",
                parameters: {
                    type: "object",
                    properties: { file_path: { type: "string" } },
                    required: ["file_path"],
                },
            },
        ],
    };
    const ctx = {
        systemPrompt: prompt,
        memory: { read: async () => ({ system: prompt + "\nUser rule" }) },
    };
    for (const input of [
        { question: "test" },
        { messages: [{ role: "user", content: "test" }] },
    ]) {
        const body = await load("tool", { ...input, catalog: [files] }, { with_model: true }, ctx);
        const list = body.tools.find((t) => t.name === "process_list");
        assert.equal(list.description, "展示授权进程");
        const show = body.tools.find((t) => t.name === "process_show");
        assert.deepEqual(show.parameters.required, ["pid", "selector"]);
        assert.deepEqual(Object.keys(show.parameters.properties), [
            "pid",
            "selector",
            "version",
            "start",
            "end",
            "offset",
        ]);
        assert.doesNotMatch(JSON.stringify(body.messages), /展示授权进程/);
        if ("question" in input)
            assert.match(String(body.messages[0].content), /User rule/);
        const fn = body.tools.find((t) => t.name === "read");
        assert.deepEqual(fn.parameters.required, [
            "pid",
            "with_model",
            "file_path",
        ]);
        assert.equal(JSON.stringify(fn).includes('"pid":8'), false);
    }
    assert.deepEqual(files.parameters[0].parameters.required, ["file_path"]);
});
test("LP names stay intact and duplicate operations require only shared fields", async () => {
    const catalog = ["bash", "bash", "read_file", "ask_user_question"].map((name, i) => ({
        id: [
            "tools.bash",
            "tools.bash_persistent",
            "tools.file_ops",
            "tools.ask_user",
        ][i],
        parameters: [
            {
                name,
                description: name,
                parameters: {
                    type: "object",
                    properties: {
                        command: { type: "string" },
                        description: { type: "string" },
                    },
                    required: i === 0 ? ["command", "description"] : ["command"],
                },
            },
        ],
    }));
    const { tools } = await load("tool", { messages: [{ role: "user", content: "test" }], catalog }, { with_model: true });
    assert.deepEqual(tools.map((t) => t.name), [
        "process_list",
        "process_show",
        "ping",
        "process_start",
        "bash",
        "read_file",
        "ask_user_question",
    ]);
    const bash = tools.find((t) => t.name === "bash");
    assert.deepEqual(bash.parameters.required, ["pid", "with_model", "command"]);
    assert.match(bash.description, /tools\.bash_persistent/);
});
test("history budget replaces old pairs with versioned links only for inference", async () => {
    const link = (selector) => ({
        read: {
            tool: "process_show",
            pid: 6,
            selector,
            version: 3,
            lines: 1,
            preview: "old",
        },
    });
    const items = [
        {
            kind: "user",
            content: "large".repeat(5000),
            _links: link("message/0"),
        },
        { kind: "model", content: "old answer", _links: link("message/1") },
        {
            kind: "user",
            content: "recent question",
            _links: link("message/2"),
        },
        { kind: "model", content: "recent answer", _links: link("message/3") },
    ];
    const ctx = {
        memory: { read: async () => ({ system: "rules", items }) },
    };
    const params = { context_limit: 4000, committed_history: true };
    const request = { question: "current", catalog: [] };
    const { messages } = await load("tool", request, { ...params, with_model: true }, ctx);
    assert.equal(messages[0].content, "rules");
    assert.deepEqual(JSON.parse(String(messages[1].content)).omitted_history, [
        link("message/0").read,
        link("message/1").read,
    ]);
    assert.deepEqual(messages.slice(2).map((r) => r.content), ["recent question", "recent answer", "current"]);
    const full = await load("tool", request, params, ctx);
    assert.equal(full[1].content, items[0].content);
});
