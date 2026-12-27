import { type CapabilityContext, type JsonObject } from "../../../types.js";
interface Job {
    id: string;
    kind: string;
    label: string;
    status: string;
    startedAt: number;
    text: string;
    owner: string;
    controller: AbortController;
    finishedAt?: number;
    detail?: string;
}
export declare function managedCommand(context: CapabilityContext, cwd: string): Promise<{
    cwd: string;
    commands: {
        run(argv: string[], options: {
            cwd: string;
            timeoutMs: number;
            signal?: AbortSignal;
        }): Promise<import("../../../types.js").CommandResult>;
        prepare?(argv: string[], cwd: string): Promise<{
            argv: string[];
            cwd: string;
            env: NodeJS.ProcessEnv;
        }>;
    };
}>;
/** State belongs to the instance; authority and cancellation belong to each call. */
export declare class ShellService {
    private context;
    private cwd;
    private pending;
    private closed;
    readonly jobs: Map<string, Job>;
    constructor(context: CapabilityContext);
    dispose(): void;
    run(shell: "bash" | "pwsh", args: JsonObject, params?: JsonObject, persistent?: boolean, context?: CapabilityContext): Promise<string>;
    private execute;
}
export declare function loadShell(shell: "bash" | "pwsh", kind: string, body: unknown, params?: JsonObject, context?: CapabilityContext, service?: ShellService, persistent?: boolean): Promise<string>;
export declare function createShell(shell: "bash" | "pwsh", context: CapabilityContext, persistent?: boolean): (kind: string, body: unknown, params?: JsonObject, request?: CapabilityContext) => Promise<string>;
export {};
