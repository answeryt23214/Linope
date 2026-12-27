import type { CapabilityContext } from "../../types.js";
export declare class ExecResult {
    readonly exit_code: number;
    readonly stdout: Buffer;
    readonly stderr: Buffer;
    constructor(exit_code: number, stdout: Buffer, stderr: Buffer);
    ok(): boolean;
}
export declare class DockerBackend {
    readonly commands: NonNullable<CapabilityContext["commands"]>;
    readonly container: string;
    readonly workdir: string;
    constructor(commands: NonNullable<CapabilityContext["commands"]>, container: string, workdir?: string);
    getcwd(): Promise<string>;
    join_path(...parts: string[]): string;
    exec_shell(command: string[], options?: {
        cwd?: string;
        timeout?: number;
        signal?: AbortSignal;
    }): Promise<ExecResult>;
    private copy;
    read_file(file: string): Promise<Buffer>;
    write_file(file: string, data: Uint8Array): Promise<void>;
}
export declare const build_backend: (commands: NonNullable<CapabilityContext["commands"]>, container: string, workdir: string) => DockerBackend;
export declare const PLUGIN_NAME = "sandbox_workspace_backend";
export declare const PLUGIN_VERSION = "1.0";
