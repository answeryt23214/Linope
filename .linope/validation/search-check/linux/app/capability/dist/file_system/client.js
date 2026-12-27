import { randomBytes } from "node:crypto";
import { mkdir, readdir, readFile, rename, writeFile, unlink, } from "node:fs/promises";
import { join } from "node:path";
import { decode, encode, request, safeKey, } from "./protocol.js";
let sequence = 0;
export async function consumeQueue(dir, name) {
    if (name.includes("..") || dir.split(/[/\\]/).includes("records"))
        return;
    await unlink(join(dir, name)).catch((error) => {
        if (error.code !== "ENOENT")
            throw error;
    });
}
export function runtimeDir(root, epoch) {
    return join(root, "runtime", safeKey(epoch));
}
export function ingressDir(root, epoch) {
    return join(runtimeDir(root, epoch), "ingress");
}
export function repliesDir(root, epoch, clientKey) {
    return join(runtimeDir(root, epoch), "replies", safeKey(clientKey));
}
export function sessionDir(root, epoch, connectionId, toKernel) {
    return join(runtimeDir(root, epoch), "sessions", safeKey(connectionId), toKernel ? "to_kernel" : "from_kernel");
}
export function diagnosticDir(root, epoch, connectionId) {
    return join(sessionDir(root, epoch, connectionId, true), "diagnostics");
}
export async function postMessage(dir, message) {
    await mkdir(dir, { recursive: true });
    sequence += 1;
    const name = `${String(Date.now()).padStart(20, "0")}-${String(sequence).padStart(6, "0")}-${randomBytes(6).toString("hex")}.json`;
    const finalPath = join(dir, name);
    const temporary = join(dir, `${name}.tmp`);
    await writeFile(temporary, encode(message));
    await rename(temporary, finalPath);
    return name;
}
export async function readReady(dir) {
    let names;
    try {
        names = await readdir(dir);
    }
    catch {
        return [];
    }
    const ready = [];
    for (const name of names
        .filter((item) => item.endsWith(".json") && !item.endsWith(".tmp"))
        .sort()) {
        ready.push({
            name,
            message: decode(await readFile(join(dir, name), "utf8")),
        });
    }
    return ready;
}
// A single mailbox reader owns replies, including those made from inside a handler.
export class KernelClient {
    root = "";
    epoch = "";
    clientKey = "c" + randomBytes(12).toString("hex");
    sessionId = "";
    nextId = 1;
    closed = false;
    listening = false;
    reader;
    pending = new Map();
    requestHandler;
    posting = Promise.resolve();
    diagnosticFailures = 0;
    diagnosticQueue = [];
    diagnosticBytes = 0;
    diagnosticTimer;
    async connect(root, epoch) {
        this.root = root;
        this.epoch = epoch;
        this.closed = false;
    }
    post(message) {
        const dir = this.sessionId
            ? sessionDir(this.root, this.epoch, this.sessionId, true)
            : ingressDir(this.root, this.epoch);
        const task = this.posting.then(async () => {
            if (this.closed)
                throw new Error("The connection closed");
            await postMessage(dir, { ...message, kernel_epoch: this.epoch });
        });
        this.posting = task.catch(() => { });
        return task;
    }
    async call(method, params = {}, timeoutMs = 330_000) {
        if (this.closed || !this.root || (!this.sessionId && method !== "hello"))
            throw new Error("The connection closed");
        const id = this.nextId++;
        if (method === "command.execute") {
            const input = params;
            const end = Date.now() + timeoutMs;
            params = {
                ...input,
                deadline_ms: Math.min(input?.deadline_ms ?? end, end),
            };
        }
        const body = this.sessionId
            ? params
            : { ...params, client_key: this.clientKey };
        return new Promise((resolve, reject) => {
            const finish = () => {
                clearTimeout(timer);
                this.pending.delete(String(id));
            };
            const timer = setTimeout(() => {
                finish();
                const requestId = params
                    ?.request_id;
                if (requestId && method === "command.execute")
                    this.notify("kernel.cancel", { request_id: requestId });
                reject(new Error(method + " timed out"));
            }, timeoutMs);
            this.pending.set(String(id), {
                resolve: (value) => {
                    finish();
                    resolve(value);
                },
                reject: (error) => {
                    finish();
                    reject(error);
                },
            });
            void this.post(request(id, method, body)).catch((error) => {
                finish();
                reject(error);
            });
            this.start();
        });
    }
    notify(method, params = {}) {
        if (!this.sessionId || this.closed)
            return;
        void this.post({ jsonrpc: "2.0", method, params }).catch((error) => this.close(error));
    }
    notifyDiagnostic(params = {}) {
        if (!this.sessionId || this.closed)
            return;
        const encoded = JSON.stringify(params);
        this.diagnosticQueue.push(params);
        this.diagnosticBytes += encoded.length;
        if (this.diagnosticQueue.length >= 32 || this.diagnosticBytes >= 64 * 1024) {
            void this.flushDiagnostics();
            return;
        }
        this.diagnosticTimer ??= setTimeout(() => {
            this.diagnosticTimer = undefined;
            void this.flushDiagnostics();
        }, 100);
    }
    async flushDiagnostics() {
        if (!this.sessionId || this.diagnosticQueue.length === 0)
            return;
        const batch = this.diagnosticQueue.splice(0, 32);
        this.diagnosticBytes = 0;
        try {
            await postMessage(diagnosticDir(this.root, this.epoch, this.sessionId), {
                jsonrpc: "2.0",
                method: "process.progress",
                params: { batch, notice: { kind: "diagnostic", events: batch } },
            });
        }
        catch {
            this.diagnosticFailures += 1;
        }
    }
    onRequest(handler) {
        this.requestHandler = handler;
    }
    listen() {
        this.listening = true;
        return this.start();
    }
    close(error = new Error("The connection closed")) {
        this.closed = true;
        for (const entry of this.pending.values())
            entry.reject(error);
    }
    start() {
        this.reader ??= this.receive()
            .catch((error) => this.close(error))
            .finally(() => {
            this.reader = undefined;
            if (!this.closed && (this.pending.size || this.listening))
                this.start();
        });
        return this.reader;
    }
    async receive() {
        let wait = 10;
        while (!this.closed && (this.pending.size || this.listening)) {
            const dir = this.sessionId
                ? sessionDir(this.root, this.epoch, this.sessionId, false)
                : repliesDir(this.root, this.epoch, this.clientKey);
            const batch = await readReady(dir);
            for (const { name, message } of batch) {
                await consumeQueue(dir, name);
                if (message.kernel_epoch && message.kernel_epoch !== this.epoch)
                    continue;
                if (message.method) {
                    void this.dispatchRequest(message).catch((error) => this.close(error));
                    continue;
                }
                const waiter = this.pending.get(String(message.id));
                if (!waiter)
                    continue;
                if (message.error) {
                    waiter.reject(new Error(message.error.message));
                    continue;
                }
                if (!this.sessionId) {
                    const hello = message.result;
                    if (hello?.protocol !== 2 ||
                        hello.kernel_epoch !== this.epoch ||
                        !hello.connection_id) {
                        waiter.reject(new Error("Incompatible kernel handshake"));
                        continue;
                    }
                    this.sessionId = hello.connection_id;
                }
                waiter.resolve(message.result);
            }
            wait = batch.length || this.pending.size ? 10 : Math.min(100, wait + 10);
            await new Promise((resolve) => setTimeout(resolve, wait));
        }
    }
    async dispatchRequest(message) {
        const { id } = message;
        let reply;
        try {
            if (!this.requestHandler)
                throw new Error("Process is not ready");
            const result = await this.requestHandler(message);
            reply = { jsonrpc: "2.0", id, result: result ?? null };
        }
        catch (error) {
            reply = {
                jsonrpc: "2.0",
                id,
                error: {
                    code: -32000,
                    message: error instanceof Error ? error.message : String(error),
                },
            };
        }
        if (id != null)
            await this.post(reply);
    }
}
