/** Owns the native PTY and its helper threads, independent of kernel/UI transport. */
import { parentPort, workerData } from "node:worker_threads";
import { spawn } from "node-pty";
const port = parentPort!;
const permit = workerData as {
  argv: string[];
  cwd: string;
  env: NodeJS.ProcessEnv;
};
const pty = spawn(permit.argv[0], permit.argv.slice(1), {
  name: "xterm-256color",
  cols: 120,
  rows: 30,
  cwd: permit.cwd,
  env: permit.env,
  ...(process.platform === "win32" ? { useConptyDll: true } : {}),
});
pty.onData((text) => {
  if (text.includes("\x1b[c")) pty.write("\x1b[?1;2c");
  if (text.includes("\x1b[6n")) pty.write("\x1b[1;1R");
  if (text.includes("\x1b[18t")) pty.write("\x1b[8;30;120t");
  port.postMessage({ type: "data", text });
});
pty.onExit(({ exitCode }) => port.postMessage({ type: "exit", exitCode }));
port.on(
  "message",
  (message: { type: string; text?: string; signal?: string }) => {
    if (message.type === "write") pty.write(message.text || "");
    else if (message.type === "kill")
      pty.kill(process.platform === "win32" ? undefined : message.signal);
  },
);
port.postMessage({ type: "ready", pid: pty.pid });
