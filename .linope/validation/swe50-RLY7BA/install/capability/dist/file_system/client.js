import { createConnection } from "node:net";
import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";
import { decode, encode, request, PROTOCOL, } from "./protocol.js";
// One reader dispatches replies and inbound calls, including nested RPCs.
export class KernelClient {
    socket;
    epoch = "";
    sessionId = "";
    nextId = 1;
    closed = false;
    finish;
    done = new Promise((resolve) => {
        this.finish = resolve;
    });
    challenge;
    pending = new Map();
    requestHandler;
    diagnosticFailures = 0;
    diagnosticQueue = [];
    diagnosticBytes = 0;
    diagnosticTimer;
    async connect(port, epoch) {
        if (this.socket || this.closed)
            throw new Error("Client already used");
        this.epoch = epoch;
        const socket = (this.socket = createConnection({
            host: "127.0.0.1",
            port,
        }));
        socket.setNoDelay(true);
        socket.setEncoding("utf8");
        let buffer = "";
        socket.on("data", (data) => {
            try {
                buffer += data;
                for (let end; (end = buffer.indexOf("\n")) >= 0;) {
                    const line = buffer.slice(0, end);
                    buffer = buffer.slice(end + 1);
                    this.receive(decode(line));
                }
                if (buffer.length > 64 * 1024 * 1024)
                    throw new Error("Frame too large");
            }
            catch (error) {
                this.close(error);
            }
        });
        socket.on("error", (e) => this.close(e));
        socket.on("close", () => this.close());
        await new Promise((resolve, reject) => {
            const timer = setTimeout(() => {
                this.close();
                reject(new Error("Connect timed out"));
            }, 300);
            socket.once("connect", () => {
                clearTimeout(timer);
                resolve();
            });
            socket.once("error", (e) => {
                clearTimeout(timer);
                reject(e);
            });
        });
    }
    async authenticate(key) {
        const client = randomBytes(16).toString("hex");
        const proof = (side, nonce, epoch) => createHmac("sha256", key)
            .update([side, nonce, epoch].join("/"))
            .digest("hex");
        this.challenge = (message) => {
            const { nonce, proof: mac, epoch, } = message.params;
            if (message.method !== "challenge" ||
                !epoch ||
                !nonce?.startsWith(client) ||
                nonce.length !== 64 ||
                !mac ||
                !/^[a-f0-9]{64}$/.test(mac) ||
                !timingSafeEqual(Buffer.from(mac), Buffer.from(proof("server", nonce, epoch))))
                throw new Error("Invalid workspace kernel proof");
            this.epoch = epoch;
            void this.post(request(1, "hello", {
                role: "admin",
                protocol: PROTOCOL,
                credential: proof("client", nonce, epoch),
            })).catch((e) => this.close(e));
        };
        return (await this.call("hello", { role: "admin", protocol: PROTOCOL, nonce: client }, 1500));
    }
    async post(message) {
        if (this.closed || !this.socket)
            throw new Error("The connection closed");
        const frame = encode({ ...message, kernel_epoch: this.epoch }) + "\n";
        if (Buffer.byteLength(frame) > 64 * 1024 * 1024)
            throw new Error("Frame too large");
        const socket = this.socket;
        await new Promise((resolve, reject) => socket.write(frame, (e) => (e ? reject(e) : resolve())));
    }
    async call(method, params = {}, timeoutMs = 330_000) {
        if (this.closed || !this.socket || (!this.sessionId && method !== "hello"))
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
        const body = params;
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
        if (this.diagnosticQueue.length >= 32 ||
            this.diagnosticBytes >= 64 * 1024) {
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
            await this.post({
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
        return this.done;
    }
    close(error = new Error("The connection closed")) {
        if (this.closed)
            return;
        this.closed = true;
        clearTimeout(this.diagnosticTimer);
        this.socket?.destroy();
        for (const entry of this.pending.values())
            entry.reject(error);
        this.finish();
    }
    receive(message) {
        if (this.closed)
            return;
        if (this.challenge) {
            const accept = this.challenge;
            this.challenge = undefined;
            accept(message);
            return;
        }
        if (message.kernel_epoch && message.kernel_epoch !== this.epoch)
            throw new Error("Kernel epoch changed");
        if (message.method) {
            void this.dispatchRequest(message).catch((e) => this.close(e));
            return;
        }
        const waiter = this.pending.get(String(message.id));
        if (!waiter)
            return;
        if (message.error) {
            waiter.reject(new Error(message.error.message));
            return;
        }
        if (!this.sessionId) {
            const hello = message.result;
            if (hello?.protocol !== PROTOCOL ||
                hello.kernel_epoch !== this.epoch ||
                !hello.connection_id)
                throw new Error("Incompatible kernel handshake");
            this.sessionId = hello.connection_id;
        }
        waiter.resolve(message.result);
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
