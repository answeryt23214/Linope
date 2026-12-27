import { bindDependencies } from "../../file_system/dependencies.js";
import assert from "node:assert/strict";
import test from "node:test";
import { resolveRange } from "../process_policy.js";
test("file mode narrows operations and keeps the workspace root", () => {
    const policy = resolveRange({
        mode: "read-only",
        workspace: "C:/work",
        request: [
            {
                kind: "file",
                alias: "workspace",
                operations: ["read", "write", "mkdir"],
                constraints: { roots: ["C:/work", "D:/elsewhere"] },
            },
            { kind: "memory", alias: "notes", operations: ["read", "invent"] },
        ],
    });
    const file = policy.resources[0];
    assert.deepEqual(file?.operations, ["read"]);
    assert.deepEqual(file?.constraints?.roots, ["C:/work", "D:/elsewhere"]);
    assert.deepEqual(policy.resources[1]?.operations, ["read"]);
});
test("an administrative ceiling removes operations and roots outside it", () => {
    const policy = resolveRange({
        mode: "workspace-write",
        request: [
            {
                kind: "file",
                alias: "workspace",
                operations: ["read", "write"],
                share: true,
                constraints: { roots: ["C:/work", "D:/secret"] },
            },
        ],
        ceiling: {
            id: "admin",
            version: 1,
            resources: [
                {
                    kind: "file",
                    alias: "workspace",
                    operations: ["read"],
                    share: false,
                    constraints: { roots: ["C:/work"] },
                },
            ],
        },
    });
    assert.deepEqual(policy.resources[0]?.operations, ["read"]);
    assert.equal(policy.resources[0]?.share, false);
    assert.deepEqual(policy.resources[0]?.constraints?.roots, ["C:/work"]);
});
test("plugin denials travel with the same policy and do not widen operations", () => {
    const policy = resolveRange({
        mode: "read-only",
        workspace: "C:/work",
        disabled: [{ capability: "tools.secret", reason: "策略禁用" }],
        request: [
            {
                kind: "file",
                alias: "workspace",
                operations: ["read", "write"],
                constraints: { roots: ["C:/work"] },
            },
        ],
    });
    assert.deepEqual(policy.resources[0]?.operations, ["read"]);
    assert.deepEqual(policy.disabled, [
        { capability: "tools.secret", reason: "策略禁用" },
    ]);
});
test("reviews reject unknown modes and keep empty operations and roots empty", () => {
    assert.throws(() => resolveRange({ mode: "unknown", request: [] }));
    const request = [
        {
            kind: "file",
            alias: "workspace",
            operations: [],
            constraints: { roots: [] },
        },
    ];
    const row = resolveRange({ request, workspace: "C:/work" }).resources[0];
    assert.deepEqual(row.operations, []);
    assert.deepEqual(row.constraints?.roots, []);
});
test("a fresh review narrows targets and compares complete path components", () => {
    const request = [
        {
            kind: "process",
            operations: ["stop"],
            constraints: { targets: ["b", "c"] },
        },
        {
            kind: "file",
            alias: "workspace",
            operations: ["read", "write"],
            constraints: { roots: ["C:/work-copy", "C:/work/sub"] },
        },
    ];
    const ceiling = {
        id: "limit",
        version: 7,
        resources: [
            { ...request[0], constraints: { targets: ["b"] } },
            { ...request[1], constraints: { roots: ["C:/work"] } },
        ],
    };
    for (const mode of ["workspace-write", "read-only", "read-only"]) {
        const result = resolveRange({
            request,
            ceiling,
            mode,
            subject: { capability: "a", instance_id: "a-1" },
        });
        assert.deepEqual(result.resources[0].constraints?.targets, ["b"]);
        assert.deepEqual(result.resources[1].constraints?.roots, ["C:/work/sub"]);
        assert.equal(result.resources[1].operations?.includes("write"), mode !== "read-only");
    }
});
test("commands in history, partial answers, explanations and multi-command replies stay inert", async () => {
    const start = "process start tools.write";
    for (const [text, finish_reason] of [
        [start, "length"],
        [start + "\n" + start, "stop"],
        ["Example: " + start, "stop"],
        ["load tool 9 -- {", "stop"],
        ["普通回答", "stop"],
    ]) {
        const turn = {
            type: "model_turn",
            finish_reason,
            blocks: [{ type: "text", text }],
        };
        const client = {
            call: async (method) => {
                assert.equal(method, "resource.operate");
                return turn;
            },
        };
        const ctx = bindDependencies(client, {
            pid: 1,
            instanceId: "a",
            generation: 1,
            kernelEpoch: "epoch",
            taskId: "task",
            requestId: "call",
            handles: {
                model: { kind: "model", operations: ["call"], handle: "m" },
                tools: { kind: "tool", operations: ["call"], handle: "t" },
                process: { kind: "process", operations: ["start"], handle: "s" },
            },
        });
        assert.deepEqual(await ctx.model.run({
            messages: [{ role: "assistant", content: start }],
        }), turn);
    }
});
