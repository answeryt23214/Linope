import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { call_model, build_payload } from "../call_model.js";
import { assemble } from "../assembler.js";
import {
  ModelTurn,
  TextBlock,
  ToolCallBlock,
  rpc_from_turn,
} from "../blocks.js";
import { request } from "../../model_API/model_interface/provider.js";

const localModel = {
  interface: "openai_chat",
  model: "test",
  base_url: "http://127.0.0.1:1",
};

test("connection loss before a response retries the same model request", async () => {
  const bodies: string[] = [];
  const server = createServer((req, res) => {
    let body = "";
    req.on("data", (chunk) => (body += chunk));
    req.on("end", () => {
      bodies.push(body);
      if (bodies.length === 1) return req.socket.destroy();
      res.end(JSON.stringify({ choices: [{ message: { content: "ok" } }] }));
    });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  try {
    const address = server.address();
    assert(address && typeof address === "object");
    const turn = await call_model(
      { ...localModel, base_url: `http://127.0.0.1:${address.port}` },
      { api_key: "local", messages: [{ role: "user", content: "hello" }] },
    );
    assert.equal(turn.text(), "ok");
    assert.equal(bodies.length, 2);
    assert.equal(bodies[0], bodies[1]);
  } finally {
    server.close();
  }
});

test("network retries are bounded and share one timeout signal", async (t) => {
  const signals = new Set<AbortSignal | null | undefined>();
  const send = t.mock.method(
    globalThis,
    "fetch",
    async (_url: unknown, init: RequestInit) => {
      signals.add(init.signal);
      throw new TypeError("fetch failed", { cause: { code: "ECONNRESET" } });
    },
  );
  await assert.rejects(
    call_model(localModel, { api_key: "local" }),
    /4 attempts.*ECONNRESET/,
  );
  assert.equal(send.mock.callCount(), 4);
  assert.equal(signals.size, 1);
});

test("cancellation interrupts backoff and prevents another fetch", async (t) => {
  const controller = new AbortController();
  const send = t.mock.method(globalThis, "fetch", async () => {
    setImmediate(() => controller.abort());
    throw new TypeError("fetch failed");
  });
  await assert.rejects(
    call_model(localModel, { api_key: "local" }, { signal: controller.signal }),
    { name: "AbortError" },
  );
  assert.equal(send.mock.callCount(), 1);
});

test("authentication and certificate failures are not retried", async (t) => {
  const send = t.mock.method(globalThis, "fetch", async () => {
    throw new TypeError("fetch failed", {
      cause: { code: "CERT_HAS_EXPIRED" },
    });
  });
  await assert.rejects(
    call_model(localModel, { api_key: "local" }),
    /fetch failed/,
  );
  assert.equal(send.mock.callCount(), 1);
  send.mock.mockImplementation(
    async () => new Response("unauthorized", { status: 401 }),
  );
  await assert.rejects(
    call_model(localModel, { api_key: "local" }),
    /HTTP 401/,
  );
  assert.equal(send.mock.callCount(), 2);
});

test("a broken stream is not replayed after the first delta", async (t) => {
  const send = t.mock.method(
    globalThis,
    "fetch",
    async () =>
      new Response(
        new ReadableStream({
          start(controller) {
            controller.enqueue(
              Buffer.from('data: {"choices":[{"delta":{"content":"ok"}}]}\n\n'),
            );
          },
          pull(controller) {
            controller.error(
              new TypeError("terminated", {
                cause: { code: "UND_ERR_SOCKET" },
              }),
            );
          },
        }),
        { headers: { "Content-Type": "text/event-stream" } },
      ),
  );
  const notices: unknown[] = [];
  await assert.rejects(
    call_model(
      localModel,
      { api_key: "local", stream: true },
      { progress: (n) => notices.push(n) },
    ),
    /terminated/,
  );
  assert.equal(send.mock.callCount(), 1);
  assert.equal(notices.length, 1);
});

test("native output becomes one RPC and bare command text is not a call", () => {
  const call = rpc_from_turn(
    new ModelTurn([new ToolCallBlock("read", { path: "a" }, "id-1", 0)]),
  );
  assert.equal(call.method, "resource.operate");
  const params = call.params as {
    calls: { tool_call_id: string; params: { capability: string } }[];
  };
  assert.equal(params.calls[0]?.tool_call_id, "id-1");
  assert.equal(params.calls[0]?.params.capability, "read");
  const answer = rpc_from_turn(
    new ModelTurn([new TextBlock("process start tools.read")]),
  );
  assert.equal(answer.method, undefined);
  assert.equal(
    (answer.result as { content: string }).content,
    "process start tools.read",
  );
});

test("tool JSON fragments assemble and incomplete calls are discarded", () => {
  const parts = [
    { type: "text-delta", text: "ok" },
    {
      type: "tool-call-delta",
      index: 0,
      id: "call",
      name: "read",
      arguments: '{"path":',
    },
    { type: "tool-call-delta", index: 0, arguments: '"a"}' },
    { type: "finish", finish_reason: "tool_calls" },
  ];
  const turn = assemble(parts);
  assert.equal(turn.text(), "ok");
  assert.deepEqual(turn.tool_calls()[0].arguments, { path: "a" });
  assert.equal(
    assemble([
      ...parts,
      { type: "finish", finish_reason: "length" },
    ]).tool_calls().length,
    0,
  );
});
test("credentials are explicit and UNSET parameters are omitted", async () => {
  const card = {
    interface: "openai_chat",
    api_key_env: "TEST_KEY",
    model: "test",
    parameters: { temperature: "UNSET", max_tokens: 50 },
  };
  await assert.rejects(build_payload(card), /secrets.resolve/);
  const payload = await build_payload(
    card,
    { messages: [] },
    { secrets: { resolve: () => "test-key" } },
  );
  assert.equal(request("openai_chat", payload).body.temperature, undefined);
});
test("real HTTP SSE reader handles split bytes and emits deltas without a paid API", async () => {
  const server = createServer((req, res) => {
    let body = "";
    req.setEncoding("utf8");
    req.on("data", (chunk) => (body += chunk));
    req.on("end", () => {
      assert.equal(req.headers.authorization, "Bearer local");
      assert.equal(JSON.parse(body).model, "test");
      res.writeHead(200, { "content-type": "text/event-stream" });
      const bytes = Buffer.from(
        'data: {"choices":[{"delta":{"content":"你好"}}]}\r\n\r\ndata: {"choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":3,"completion_tokens":2}}\n\ndata: [DONE]\n\n',
      );
      for (let i = 0; i < bytes.length; i += 7)
        res.write(bytes.subarray(i, i + 7));
      res.end();
    });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  try {
    const address = server.address();
    assert(address && typeof address === "object");
    const notices: unknown[] = [];
    const turn = await call_model(
      {
        interface: "openai_chat",
        model: "test",
        base_url: `http://127.0.0.1:${address.port}`,
        parameters: {},
      },
      {
        api_key: "local",
        stream: true,
        messages: [{ role: "user", content: "hello" }],
      },
      { progress: (n) => notices.push(n) },
    );
    assert.equal(turn.text(), "你好");
    assert.equal(notices.length, 1);
    assert.equal(turn.usage?.input, 3);
  } finally {
    await new Promise<void>((resolve, reject) =>
      server.close((error) => (error ? reject(error) : resolve())),
    );
  }
});
