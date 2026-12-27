export interface OwnedPty {
    pid: number;
    write(text: string): void;
    kill(signal?: string): void;
    onData(callback: (text: string) => void): void;
    onExit(callback: (event: {
        exitCode: number;
    }) => void): void;
    dispose(): Promise<void>;
}
export declare function createPty(permit: {
    argv: string[];
    cwd: string;
    env: NodeJS.ProcessEnv;
}): Promise<OwnedPty>;
