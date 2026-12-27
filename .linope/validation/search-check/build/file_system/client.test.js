import assert from "node:assert/strict";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { consumeQueue, postMessage, readReady } from "./client.js";
import { decode, request } from "./protocol.js";
import { beginSerial } from "../process_adapter.js";
test("temporary files are ignored and a large message round-trips", async () => {
    const dir = await mkdtemp(join(tmpdir(), "linope-file-"));
    try {
        await writeFile(join(dir, "pending.json.tmp"), "{\"jsonrpc\":\"2.0\"}");
        assert.deepEqual(await readReady(dir), []);
        const body = "x".repeat(1024 * 1024 + 32);
        await postMessage(dir, request(1, "kernel.ping", { body }));
        const ready = await readReady(dir);
        assert.equal(ready.length, 1);
        assert.equal((ready[0]?.message.params).body.length, body.length);
        assert.throws(() => decode("{"), /Damaged message/);
    }
    finally {
        await rm(dir, { recursive: true, force: true });
    }
});
test("duplicate request files keep both payloads until the kernel dedupes", async () => {
    const dir = await mkdtemp(join(tmpdir(), "linope-dup-"));
    try {
        await postMessage(dir, request("req_A1", "broker.call", { text: "one" }));
        await postMessage(dir, request("req_A1", "broker.call", { text: "one" }));
        const ready = await readReady(dir);
        assert.equal(ready.length, 2);
        assert.equal(ready[0]?.message.id, "req_A1");
        assert.equal(ready[1]?.message.id, "req_A1");
        assert.equal(await readFile(join(dir, ready[0].name), "utf8").then((text) => text.includes("one")), true);
    }
    finally {
        await rm(dir, { recursive: true, force: true });
    }
});
test("consuming a queue copy leaves the canonical record", async () => {
    const dir = await mkdtemp(join(tmpdir(), "linope-record-"));
    try {
        const records = join(dir, "records");
        await mkdir(records);
        const record = join(records, "rec.json");
        await writeFile(record, "{\"jsonrpc\":\"2.0\",\"id\":1,\"result\":{\"text\":\"kept\"}}");
        await consumeQueue(records, "rec.json");
        assert.equal(await readFile(record, "utf8"), "{\"jsonrpc\":\"2.0\",\"id\":1,\"result\":{\"text\":\"kept\"}}");
        await postMessage(dir, request(1, "kernel.ping", {}));
        const ready = await readReady(dir);
        await consumeQueue(dir, ready[0].name);
        assert.equal(await readFile(record, "utf8").then((text) => text.includes("kept")), true);
    }
    finally {
        await rm(dir, { recursive: true, force: true });
    }
});
test("a busy serial call fails instead of waiting", () => {
    const state = { busy: false };
    beginSerial(state);
    assert.throws(() => beginSerial(state), /Reentrant call/);
});
test("diagnostic delivery failures stay counted and do not throw", async () => {
    const { KernelClient, diagnosticDir } = await import("./client.js");
    const client = new KernelClient();
    await client.connect(join(tmpdir(), "missing-linope-root"), "epoch");
    client.notifyDiagnostic({ request_id: "A", notice: { kind: "diagnostic" } });
    assert.equal(client.diagnosticFailures, 0);
    assert.equal(typeof diagnosticDir, "function");
});
