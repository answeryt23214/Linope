import { cp, mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { turn_from_payload } from "../../../capability/model/model_runtime/blocks.ts";
import { KernelService } from "./kernel-service.mjs";

const repo = resolve(import.meta.dirname, "../../..");
const scheduler = "context_scheduler.linope_scheduler";

type Client = {
  call(method: string, params?: object, timeout?: number): Promise<any>;
};

export type Session = {
  workspace: string;
  client: Client;
  command: (...argv: string[]) => Promise<any>;
  ask: (question: string) => Promise<string>;
};

export async function withKernel(
  run: (session: Session) => Promise<void>,
  { source, workspace: existing }: { source?: string; workspace?: string } = {},
) {
  const workspace = existing || await mkdtemp(join(tmpdir(), "linope-qa-"));
  if (!existing && source) {
    await cp(source, workspace, {
      recursive: true,
      force: false,
      errorOnExist: true,
    });
  }
  const service = new KernelService({ install: repo, workspace });
  try {
    await service.connect({ start: !existing });
    const client = service.client as Client;
    const command = (...argv: string[]) =>
      client.call(
        "command.execute",
        { argv, request_id: crypto.randomUUID() },
        330_000,
      );
    const ask = async (question: string) => {
      const { processes } = await command("process", "start", scheduler);
      const { pid, instance_id } = processes[0];
      try {
        const answer = await command(
          "load", "tool", String(pid), "with", "model", "--", question,
        );
        if (typeof answer === "string") return answer;
        const text = turn_from_payload(answer)?.text();
        if (text === undefined) throw new Error("Missing final answer");
        return text;
      } finally {
        if (existing) await client.call("process.stop", { instance_id });
      }
    };
    await run({ workspace, client, command, ask });
  } finally {
    if (!existing) await service.client?.call("kernel.stop", {}, 10000).catch(() => {});
    service.close();
  }
}

