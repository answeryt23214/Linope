import {
  existsSync,
  statSync,
  mkdirSync,
  readFileSync,
  realpathSync,
  openSync,
  closeSync,
} from "node:fs";
import { spawn } from "node:child_process";
import { resolve, join, dirname, isAbsolute, relative } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
const installed = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const delay = (ms) => new Promise((r) => setTimeout(r, ms));
export function locations(options = {}) {
  const install = realpathSync(
    options.install || process.env.LINOPE_ROOT || installed,
  );
  const workspace = realpathSync(
    options.workspace || process.env.LINOPE_WORKSPACE || process.cwd(),
  );
  return { install, workspace };
}
export function kernelBinary(install) {
  const name =
    process.platform === "win32" ? "linope-kernel.exe" : "linope-kernel";
  const candidates = [
    "kernel/target/debug",
    "kernel/target/release",
    "dist",
  ].map((p) => join(install, p, name));
  const binary = candidates
    .filter(existsSync)
    .sort((a, b) => statSync(b).mtimeMs - statSync(a).mtimeMs)[0];
  if (!binary)
    throw new Error(
      "内核尚未构建，请执行 cargo build --manifest-path kernel/Cargo.toml",
    );
  return binary;
}
export class KernelService {
  client = null;
  snapshot = null;
  stopped = false;
  listeners = new Set();
  connecting = null;
  constructor(options = {}) {
    Object.assign(this, locations(options));
    this.Client = options.Client;
  }
  subscribe(listener) {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
  emit(event) {
    for (const listener of this.listeners) listener(event);
  }
  async open() {
    if (!this.Client) {
      const module = await import(
        pathToFileURL(
          join(this.install, "capability/dist/file_system/client.js"),
        ).href
      );
      this.Client = module.KernelClient;
    }
    const info = JSON.parse(
      readFileSync(join(this.workspace, ".linope/kernel.json"), "utf8"),
    );
    if (
      info.transport !== "file_system" ||
      info.protocol !== 2 ||
      typeof info.epoch !== "string" ||
      !/^[a-zA-Z0-9_-]+$/.test(info.epoch) ||
      !Number.isSafeInteger(info.pid) ||
      info.pid <= 0 ||
      typeof info.root !== "string" ||
      !isAbsolute(info.root) ||
      relative(join(this.workspace, ".linope", "file_system"), info.root) !== ""
    )
      throw new Error("工作区端点协议不兼容，请重新构建并启动内核");
    process.kill(info.pid, 0);
    const client = new this.Client();
    try {
      await client.connect(info.root, info.epoch);
      await client.call(
        "hello",
        {
          protocol: 2,
          role: "admin",
          credential: readFileSync(
            join(this.workspace, ".linope/admin.token"),
            "utf8",
          ).trim(),
        },
        1500,
      );
      const pong = await client.call("kernel.ping", {}, 1500);
      if (pong.epoch !== info.epoch) throw new Error("内核代次已变更");
      const snapshot = await client.call("kernel.snapshot", {}, 1500);
      if (
        snapshot.epoch !== info.epoch ||
        relative(this.workspace, snapshot.workspace) !== ""
      )
        throw new Error("内核工作区或运行代次已变更");
      this.client?.close();
      this.client = client;
      this.snapshot = snapshot;
      this.epoch = info.epoch;
      this.seq = snapshot.seq;
      return snapshot;
    } catch (error) {
      client.close();
      throw error;
    }
  }
  async connect({ start = true } = {}) {
    if (this.connecting) return this.connecting;
    this.connecting = this.ensure(start).finally(() => {
      this.connecting = null;
    });
    return this.connecting;
  }
  async ensure(start) {
    this.emit({
      kind: "connection",
      data: { state: "connecting", workspace: this.workspace },
    });
    try {
      let snapshot;
      try {
        snapshot = await this.open();
      } catch (first) {
        if (!start) throw first;
        mkdirSync(join(this.workspace, ".linope"), { recursive: true });
        const fd = openSync(
          join(this.workspace, ".linope/kernel-service.log"),
          "a",
        );
        try {
          const child = spawn(
            kernelBinary(import.meta.dirname),
            ["serve", "--workspace", this.workspace, "--install", this.install],
            {
              cwd: this.workspace,
              detached: true,
              windowsHide: true,
              stdio: ["ignore", fd, fd],
            },
          );
          this.spawnError = null;
          child.once("error", (error) => {
            this.spawnError = error;
          });
          child.unref();
        } finally {
          closeSync(fd);
        }
        let error = first;
        for (let n = 0; n < 60; n++) {
          if (this.stopped) throw new Error("连接已关闭");
          if (this.spawnError) throw this.spawnError;
          await delay(100);
          try {
            snapshot = await this.open();
            break;
          } catch (e) {
            error = e;
          }
        }
        if (!snapshot) throw error;
      }
      this.emit({ kind: "kernel.snapshot", data: snapshot });
      this.emit({
        kind: "connection",
        data: { state: "ready", workspace: this.workspace },
      });
      return snapshot;
    } catch (error) {
      this.emit({
        kind: "connection",
        data: { state: "failed", message: error.message },
      });
      throw error;
    }
  }
  async call(method, params = {}) {
    if (!this.client) throw new Error("内核未连接");
    return this.client.call(method, params);
  }
  async watch() {
    let stalledSince;
    while (!this.stopped) {
      try {
        if (!this.client) await this.connect({ start: false });
        const info = JSON.parse(
          readFileSync(join(this.workspace, ".linope/kernel.json"), "utf8"),
        );
        if (info.epoch !== this.epoch) throw new Error("内核已重启");
        process.kill(info.pid, 0);
        const reply = await this.client.call(
          "kernel.events",
          { seq: this.seq },
          2000,
        );
        if (reply.need_snapshot) {
          this.snapshot = await this.client.call("kernel.snapshot", {}, 2000);
          this.seq = this.snapshot.seq;
          this.emit({ kind: "kernel.snapshot", data: this.snapshot });
        } else
          for (const event of reply.events) {
            if (event.seq <= this.seq) continue;
            this.seq = event.seq;
            this.emit({ ...event, turn_id: event.request_id });
          }
        stalledSince = undefined;
      } catch (error) {
        if (this.stopped) return;
        // A slow context commit can delay polling without breaking the
        // command channel. Retry from the same sequence, checking the epoch
        // and liveness on every pass, before dropping other pending calls.
        if (/^kernel\.(events|snapshot) timed out$/.test(error.message)) {
          stalledSince ??= performance.now();
          if (performance.now() - stalledSince < 15_000) continue;
        }
        stalledSince = undefined;
        this.client?.close();
        this.client = null;
        this.emit({
          kind: "connection",
          data: { state: "disconnected", message: error.message },
        });
        await delay(700);
      }
      await delay(100);
    }
  }
  close() {
    this.stopped = true;
    this.client?.close();
    this.client = null;
  }
}

