import assert from "node:assert/strict";
import test from "node:test";
import { createServer } from "node:net";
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
                const frame = (id, result) => JSON.stringify({ jsonrpc: "2.0", id, result }) + "\n";
                if (seen === 1)
                    socket.write(frame(msg.id, {
                        protocol: 2,
                        kernel_epoch: "e",
                        connection_id: "c",
                    }));
                if (seen === 3) {
                    const bytes = Buffer.from(frame(3, "中文") + "" + frame(2, "x".repeat(1024 * 1024)));
                    const pos = bytes.indexOf("中") + 1;
                    socket.write(bytes.subarray(0, pos));
                    socket.write(bytes.subarray(pos));
                }
                if (seen === 4)
                    socket.end();
            }
        });
    });
    server.listen(0, "127.0.0.1");
    await once(server, "listening");
    const client = new KernelClient();
    try {
        await client.connect(server.address().port, "e");
        await client.call("hello");
        const [a, b] = await Promise.all([client.call("a"), client.call("b")]);
        assert.equal(a.length, 1024 * 1024);
        assert.equal(b, "中文");
        await assert.rejects(client.call("lost"), /closed/);
        assert.throws(() => decode("{"), /Damaged message/);
    }
    finally {
        client.close();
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
