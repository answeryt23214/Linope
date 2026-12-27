import assert from "node:assert/strict";
import test from "node:test";
import { createServer } from "node:net";
import { createInterface } from "node:readline";
import { once } from "node:events";
import { KernelClient } from "./client.js";
import { decode } from "./protocol.js";
import { beginSerial } from "../process_adapter.js";

test("split UTF-8 frames, coalesced replies and disconnect", async () => {
  const server = createServer((socket) => {
    let seen = 0;
    socket.on("data", (data) => {
      for (const line of data.toString().trim().split("\n")) {
        const msg = decode(line);
        seen++;
        const frame = (id: unknown, result: unknown) =>
          JSON.stringify({ jsonrpc: "2.0", id, result }) + "\n";
        if (seen === 1)
          socket.write(
            frame(msg.id, {
              protocol: 2,
              kernel_epoch: "e",
              connection_id: "c",
            }),
          );
        if (seen === 3) {
          const bytes = Buffer.from(
            frame(3, "中文") + "" + frame(2, "x".repeat(1024 * 1024)),
          );
          const pos = bytes.indexOf("中") + 1;
          socket.write(bytes.subarray(0, pos));
          socket.write(bytes.subarray(pos));
        }
        if (seen === 4) socket.end();
      }
    });
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const client = new KernelClient();
  try {
    await client.connect((server.address() as { port: number }).port, "e");
    await client.call("hello");
    const [a, b] = await Promise.all([client.call("a"), client.call("b")]);
    assert.equal((a as string).length, 1024 * 1024);
    assert.equal(b, "中文");
    await assert.rejects(client.call("lost"), /closed/);
    assert.throws(() => decode("{"), /Damaged message/);
  } finally {
    client.close();
    server.close();
  }
});
test("a six-minute command waits for its reply and explicit deadlines still cancel", async (t) => {
  const server = createServer();
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const client = new KernelClient();
  const connected = once(server, "connection");
  await client.connect((server.address() as { port: number }).port, "e");
  const [socket] = await connected;
  const lines = createInterface({ input: socket })[Symbol.asyncIterator]();
  const next = async () => {
    const line = await lines.next();
    assert(!line.done, "connection closed before the next frame");
    return decode(line.value);
  };
  const reply = (id: unknown, result: unknown) =>
    socket.write(JSON.stringify({ jsonrpc: "2.0", id, result }) + "\n");
  try {
    const hello = client.call("hello");
    reply((await next()).id, {
      protocol: 2,
      kernel_epoch: "e",
      connection_id: "c",
    });
    await hello;
    t.mock.timers.enable({ apis: ["Date", "setTimeout"] });
    const answer = client.call("command.execute", { request_id: "slow" });
    const command = await next();
    assert.deepEqual(command.params, { request_id: "slow" });
    t.mock.timers.tick(360_000);
    reply(command.id, "done");
    assert.equal(await answer, "done");

    const cancelled = assert.rejects(
      client.call("command.execute", {
        request_id: "short",
        deadline_ms: Date.now() + 500,
      }),
      /timed out/,
    );
    assert.equal((await next()).method, "command.execute");
    t.mock.timers.tick(500);
    await cancelled;
    const cancel = await next();
    assert.equal(cancel.method, "kernel.cancel");
    assert.deepEqual(cancel.params, { request_id: "short" });
  } finally {
    client.close();
    socket.destroy();
    server.close();
  }
});

test("a busy serial call fails instead of waiting", () => {
  const state = { busy: false };
  beginSerial(state);
  assert.throws(() => beginSerial(state), /Reentrant call/);
});

test("diagnostic delivery failures stay counted and do not throw", async () => {
  const client = new KernelClient();
  client.close();
  client.notifyDiagnostic({ request_id: "A", notice: { kind: "diagnostic" } });
  assert.equal(client.diagnosticFailures, 0);
});
