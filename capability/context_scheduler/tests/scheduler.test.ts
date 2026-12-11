import { test } from "node:test";
import assert from "node:assert/strict";
import { model_body } from "../compose.js";
import { clamp_selector, read_selector } from "../kernel_scheduler.js";
import { load } from "../seat_plugin.js";
test("compose preserves system/history order and avoids duplicate current question", () => {
  assert.deepEqual(
    model_body("fixed", "new", [
      { kind: "system", content: "fixed" },
      { kind: "user", content: "old" },
      { kind: "model", content: "answer" },
      { kind: "user", content: "new" },
    ]),
    {
      messages: [
        { role: "system", content: "fixed" },
        { role: "user", content: "old" },
        { role: "model", content: "answer" },
        { role: "user", content: "new" },
      ],
    },
  );
});
for (const [address, selector, expected] of [
  ["chat/message/8", "message/0-1", "message/0-1"],
  ["chat/message/2", "", "chat/message/0-2"],
  ["chat/message/8", "", "chat/message/3-8"],
  ["chat/message/20", "message/0-20", "chat/message/15-20"],
])
  test(`selector shortening ${address} ${selector}`, () =>
    assert.equal(clamp_selector(address, selector)[0], expected));
test("wide selectors do not read memory and malformed selectors fail", async () => {
  let calls = 0;
  await assert.rejects(
    read_selector("message/0-6", {
      memory: {
        read: async () => {
          calls++;
        },
      },
    }),
  );
  assert.equal(calls, 0);
  assert.throws(() => clamp_selector("message/nope"));
  await read_selector("message/0-5", {
    memory: {
      read: async () => {
        calls++;
        return [];
      },
    },
  });
  assert.equal(calls, 1);
});
test("conversation invokes explicit tools, supplies failures to model, ignores reasoning and stops at limit", async () => {
  let step = 0;
  const requests: unknown[] = [],
    context = {
      memory: { read: async () => ({ system: "system", items: [] }) },
      model: {
        run: async (body: unknown) => {
          requests.push(body);
          return step++ === 0
            ? {
                type: "model_turn",
                blocks: [
                  { type: "reasoning", text: "private" },
                  {
                    type: "tool-call",
                    id: "a",
                    name: "read",
                    arguments: { path: "a" },
                  },
                ],
              }
            : {
                type: "model_turn",
                blocks: [{ type: "text", text: "answer" }],
              };
        },
      },
      tools: {
        list: () => [],
        call: async () => {
          throw new Error("read failed");
        },
      },
    };
  assert.equal(await load("tool", "question", {}, context), "answer");
  assert(JSON.stringify(requests[1]).includes("read failed"));
  assert(!JSON.stringify(requests[1]).includes("private"));
  step = 0;
  await assert.rejects(
    load("tool", "question", { max_turns: 1 }, context),
    /max_turns/,
  );
  await assert.rejects(load("tool", "q"), /memory.read/);
});
