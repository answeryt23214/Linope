import type { KernelClient } from "./file_system/client.js";
import type { HelloResult, Delivery } from "./file_system/protocol.js";
import type { Capability, CapabilityContext } from "./types.js";
type CapabilityFactory = (name: string, context?: CapabilityContext) => Capability;
export declare function factoryFromPlugin(capability: string, plugin: Record<string, unknown>): CapabilityFactory;
export declare function beginSerial(state: {
    busy: boolean;
}): void;
export declare class ProcessAdapter {
    private readonly name;
    private readonly client;
    private readonly hello;
    private readonly factory;
    private capability;
    private capacity;
    private handles;
    constructor(name: string, client: KernelClient, hello: HelloResult, factory: CapabilityFactory);
    private tools;
    private workspace;
    private prompt;
    private active;
    private refreshHandles;
    serve(): Promise<void>;
    handle(kind: string, body: unknown, requestId: string, options?: Record<string, unknown>, taskId?: string, deadlineMs?: number, fileScope?: Delivery["file_scope"]): Promise<unknown>;
    dispose(): Promise<void>;
    private context;
}
export {};
