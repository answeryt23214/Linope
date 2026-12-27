import { Worker } from "node:worker_threads";
export interface OwnedPty {
  pid: number;
  write(text: string): void;
  kill(signal?: string): void;
  onData(callback: (text: string) => void): void;
  onExit(callback: (event: { exitCode: number }) => void): void;
  dispose(): Promise<void>;
}
export async function createPty(permit: {
  argv: string[];
  cwd: string;
  env: NodeJS.ProcessEnv;
}): Promise<OwnedPty> {
  const worker = new Worker(new URL("./pty-worker.js", import.meta.url), {
      workerData: permit,
    }),
    dataListeners: ((text: string) => void)[] = [],
    exitListeners: ((event: { exitCode: number }) => void)[] = [],
    pending: string[] = [];
  let ready = false;
  let exit: { exitCode: number } | undefined;
  return new Promise((resolve, reject) => {
    const failed = (error: Error) => {
      if (!ready) reject(error);
      else {
        exit = { exitCode: -1 };
        for (const fn of exitListeners) fn(exit);
      }
      void worker.terminate();
    };
    worker.on("error", failed);
    worker.on(
      "message",
      (message: {
        type: string;
        pid?: number;
        text?: string;
        exitCode?: number;
      }) => {
        if (message.type === "data") {
          const text = message.text || "";
          if (dataListeners.length) for (const fn of dataListeners) fn(text);
          else pending.push(text);
        }
        if (message.type === "exit") {
          exit = { exitCode: message.exitCode ?? -1 };
          for (const fn of exitListeners) fn(exit);
          void worker.terminate();
        }
        if (message.type === "ready") {
          ready = true;
          resolve({
            pid: message.pid!,
            write: (text) => worker.postMessage({ type: "write", text }),
            kill: (signal) => worker.postMessage({ type: "kill", signal }),
            onData: (fn) => {
              dataListeners.push(fn);
              for (const text of pending.splice(0)) fn(text);
            },
            onExit: (fn) => {
              exitListeners.push(fn);
              if (exit) fn(exit);
            },
            dispose: async () => {
              await worker.terminate();
            },
          });
        }
      },
    );
    worker.on("exit", (code) => {
      if (!ready)
        reject(new Error(`PTY worker exited during startup (${code})`));
      else if (!exit) {
        exit = { exitCode: code };
        for (const fn of exitListeners) fn(exit);
      }
    });
  });
}
