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
/** One explicit instance per owner; no PID, global session or kernel dependency. */
export declare class ShellService {
    private context;
    private cwd;
    readonly jobs: Map<string, Job>;
    constructor(context: CapabilityContext);
    dispose(): void;
    run(shell: "bash" | "pwsh", args: JsonObject, params?: JsonObject, persistent?: boolean): Promise<string>;
}
export declare function loadShell(shell: "bash" | "pwsh", kind: string, body: unknown, params?: JsonObject, context?: CapabilityContext, service?: ShellService, persistent?: boolean): Promise<string>;
export {};
