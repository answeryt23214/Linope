import { type RpcMessage, type HelloResult } from "./protocol.js";
export declare class KernelClient {
    private socket?;
    private epoch;
    private sessionId;
    private nextId;
    private closed;
    private finish;
    private readonly done;
    private challenge?;
    private readonly pending;
    private requestHandler?;
    diagnosticFailures: number;
    private diagnosticQueue;
    private diagnosticBytes;
    private diagnosticTimer?;
    connect(port: number, epoch: string): Promise<void>;
    authenticate(key: string): Promise<HelloResult>;
    private post;
    call(method: string, params?: unknown, timeoutMs?: number): Promise<unknown>;
    notify(method: string, params?: unknown): void;
    notifyDiagnostic(params?: unknown): void;
    private flushDiagnostics;
    onRequest(handler: (message: RpcMessage) => Promise<unknown>): void;
    listen(): Promise<void>;
    close(error?: Error): void;
    private receive;
    private dispatchRequest;
}
