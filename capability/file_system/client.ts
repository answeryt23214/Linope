import { createConnection, type Socket } from "node:net";
import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";
import {
  decode,
  encode,
  request,
  type RpcMessage,
  type HelloResult,
  PROTOCOL,
} from "./protocol.js";

type Pending = { resolve(value: unknown): void; reject(error: Error): void };

// One reader dispatches replies and inbound calls, including nested RPCs.
export class KernelClient {
  private socket?: Socket;
  private epoch = "";
  private sessionId = "";
  private nextId = 1;
  private closed = false;
  private finish!: () => void;
  private readonly done = new Promise<void>((resolve) => {
    this.finish = resolve;
  });
  private challenge?: (msg: RpcMessage) => void;
  private readonly pending = new Map<string, Pending>();
  private requestHandler?: (message: RpcMessage) => Promise<unknown>;
  diagnosticFailures = 0;
  private diagnosticQueue: unknown[] = [];
  private diagnosticBytes = 0;
  private diagnosticTimer?: ReturnType<typeof setTimeout>;

  async connect(port: number, epoch: string): Promise<void> {
    if (this.socket || this.closed) throw new Error("Client already used");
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
      } catch (error) {
        this.close(error as Error);
      }
    });
    socket.on("error", (e) => this.close(e));
    socket.on("close", () => this.close());
    await new Promise<void>((resolve, reject) => {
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
  async authenticate(key: string): Promise<HelloResult> {
    const client = randomBytes(16).toString("hex");
    const proof = (side: string, nonce: string, epoch: string) =>
      createHmac("sha256", key)
        .update([side, nonce, epoch].join("/"))
        .digest("hex");
    this.challenge = (message) => {
      const {
        nonce,
        proof: mac,
        epoch,
      } = message.params as Record<string, string>;
      if (
        message.method !== "challenge" ||
        !epoch ||
        !nonce?.startsWith(client) ||
        nonce.length !== 64 ||
        !mac ||
        !/^[a-f0-9]{64}$/.test(mac) ||
        !timingSafeEqual(
          Buffer.from(mac),
          Buffer.from(proof("server", nonce, epoch)),
        )
      )
        throw new Error("Invalid workspace kernel proof");
      this.epoch = epoch;
      void this.post(
        request(1, "hello", {
          role: "admin",
          protocol: PROTOCOL,
          credential: proof("client", nonce, epoch),
        }),
      ).catch((e) => this.close(e));
    };
    return (await this.call(
      "hello",
      { role: "admin", protocol: PROTOCOL, nonce: client },
      1500,
    )) as HelloResult;
  }
  private async post(message: RpcMessage): Promise<void> {
    if (this.closed || !this.socket) throw new Error("The connection closed");
    const frame = encode({ ...message, kernel_epoch: this.epoch }) + "\n";
    if (Buffer.byteLength(frame) > 64 * 1024 * 1024)
      throw new Error("Frame too large");
    const socket = this.socket;
    await new Promise<void>((resolve, reject) =>
      socket.write(frame, (e) => (e ? reject(e) : resolve())),
    );
  }
  async call(
    method: string,
    params: unknown = {},
    timeoutMs: number | undefined =
      method === "command.execute" ? undefined : 330_000,
  ): Promise<unknown> {
    if (this.closed || !this.socket || (!this.sessionId && method !== "hello"))
      throw new Error("The connection closed");
    const command =
      method === "command.execute"
        ? (params as { request_id?: string; deadline_ms?: number })
        : undefined;
    // Explicit caller deadlines still cancel the request, including while queued.
    if (command?.deadline_ms != null) {
      const remaining = command.deadline_ms - Date.now();
      if (!Number.isSafeInteger(remaining) || remaining <= 0)
        throw new Error("Request expired");
      timeoutMs = Math.min(timeoutMs ?? remaining, remaining);
    }
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      let timer: ReturnType<typeof setTimeout> | undefined;
      const finish = () => {
        clearTimeout(timer);
        this.pending.delete(String(id));
      };
      if (timeoutMs !== undefined) {
        timer = setTimeout(() => {
          finish();
          if (command?.request_id)
            this.notify("kernel.cancel", { request_id: command.request_id });
          reject(new Error(method + " timed out"));
        }, timeoutMs);
      }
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
      void this.post(request(id, method, params)).catch((error) => {
        finish();
        reject(error);
      });
    });
  }
  notify(method: string, params: unknown = {}): void {
    if (!this.sessionId || this.closed) return;
    void this.post({ jsonrpc: "2.0", method, params }).catch((error) =>
      this.close(error),
    );
  }
  notifyDiagnostic(params: unknown = {}): void {
    if (!this.sessionId || this.closed) return;
    const encoded = JSON.stringify(params);
    this.diagnosticQueue.push(params);
    this.diagnosticBytes += encoded.length;
    if (
      this.diagnosticQueue.length >= 32 ||
      this.diagnosticBytes >= 64 * 1024
    ) {
      void this.flushDiagnostics();
      return;
    }
    this.diagnosticTimer ??= setTimeout(() => {
      this.diagnosticTimer = undefined;
      void this.flushDiagnostics();
    }, 100);
  }
  private async flushDiagnostics(): Promise<void> {
    if (!this.sessionId || this.diagnosticQueue.length === 0) return;
    const batch = this.diagnosticQueue.splice(0, 32);
    this.diagnosticBytes = 0;
    try {
      await this.post({
        jsonrpc: "2.0",
        method: "process.progress",
        params: { batch, notice: { kind: "diagnostic", events: batch } },
      });
    } catch {
      this.diagnosticFailures += 1;
    }
  }
  onRequest(handler: (message: RpcMessage) => Promise<unknown>): void {
    this.requestHandler = handler;
  }
  listen(): Promise<void> {
    return this.done;
  }
  close(error = new Error("The connection closed")): void {
    if (this.closed) return;
    this.closed = true;
    clearTimeout(this.diagnosticTimer);
    this.socket?.destroy();
    for (const entry of this.pending.values()) entry.reject(error);
    this.finish();
  }
  private receive(message: RpcMessage) {
    if (this.closed) return;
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
    if (!waiter) return;
    if (message.error) {
      waiter.reject(new Error(message.error.message));
      return;
    }
    if (!this.sessionId) {
      const hello = message.result as HelloResult;
      if (
        hello?.protocol !== PROTOCOL ||
        hello.kernel_epoch !== this.epoch ||
        !hello.connection_id
      )
        throw new Error("Incompatible kernel handshake");
      this.sessionId = hello.connection_id;
    }
    waiter.resolve(message.result);
  }
  private async dispatchRequest(message: RpcMessage): Promise<void> {
    const { id } = message;
    let reply: RpcMessage;
    try {
      if (!this.requestHandler) throw new Error("Process is not ready");
      const result = await this.requestHandler(message);
      reply = { jsonrpc: "2.0", id, result: result ?? null };
    } catch (error) {
      reply = {
        jsonrpc: "2.0",
        id,
        error: {
          code: -32000,
          message: error instanceof Error ? error.message : String(error),
        },
      };
    }
    if (id != null) await this.post(reply);
  }
}
