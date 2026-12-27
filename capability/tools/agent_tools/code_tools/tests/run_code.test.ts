import { test } from "node:test";
import assert from "node:assert/strict";
import { load } from "../run_code_plugin.js";
test("TS code calls explicit tools, emits output and returns JSON", async () => {
  const result = JSON.parse(
    await load(
      "tool",
      {
        description: "test",
        code: "const value: number = await tools.double({pid:3,n:3}); text(value); return {value};",
      },
      {},
      {
        tools: {
          list: () => [{ name: "double", description: "", parameters: {} }],
          call: async (pid, name, args) => {
            assert.equal(pid, 3);
            assert.equal(name, "double");
            assert.deepEqual(args, { n: 3 });
            return Number(args.n) * 2;
          },
        },
      },
    ),
  );
  assert.equal(result.success, true);
  assert.deepEqual(result.result, { value: 6 });
  assert.deepEqual(result.logs, ["6"]);
});
test("VM timeout terminates infinite code and the next execution still works", async () => {
  const result = JSON.parse(
    await load("tool", {
      description: "test",
      code: "while(true) {}",
      timeoutMs: 200,
    }),
  );
  assert.equal(result.success, false);
  assert.equal(result.kind, "timeout");
  const next = JSON.parse(
    await load("tool", { description: "test", code: "return 7;" }),
  );
  assert.equal(next.result, 7);
});
test("cancellation reaches an awaited host tool", async () => {
  const abort = new AbortController();
  setTimeout(() => abort.abort(), 200);
  const result = JSON.parse(
    await load(
      "tool",
      { description: "test", code: "await tools.wait({pid:4});" },
      {},
      {
        signal: abort.signal,
        tools: {
          list: () => [{ name: "wait", description: "", parameters: {} }],
          call: async (_pid, _name, _args, signal) =>
            new Promise((resolve, reject) => {
              signal?.addEventListener(
                "abort",
                () => reject(new Error("cancelled")),
                { once: true },
              );
            }),
        },
      },
    ),
  );
  assert.equal(result.success, false);
  assert.equal(result.kind, "aborted");
});
