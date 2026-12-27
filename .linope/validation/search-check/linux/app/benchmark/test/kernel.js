import { cp, mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { turn_from_payload } from "../../capability/dist/model/model_runtime/blocks.js";
import { KernelService } from "../../scripts/kernel-service.mjs";
const repo = resolve(import.meta.dirname, "../..");
const scheduler = "context_scheduler.linope_scheduler";
export async function withKernel(run, { source, workspace: existing } = {}) {
    const workspace = existing || await mkdtemp(join(tmpdir(), "linope-qa-"));
    if (!existing && source) {
        await cp(source, workspace, {
            recursive: true,
            force: false,
            errorOnExist: false,
        });
    }
    const service = new KernelService({ install: repo, workspace });
    try {
        await service.connect({ start: !existing });
        const client = service.client;
        const command = (...argv) => client.call("command.execute", { argv, request_id: crypto.randomUUID() }, 330_000);
        const ask = async (question) => {
            const { processes } = await command("process", "start", scheduler);
            const { pid, instance_id } = processes[0];
            try {
                const answer = await command("load", "tool", String(pid), "with", "model", "--", question);
                if (typeof answer === "string")
                    return answer;
                const text = turn_from_payload(answer)?.text();
                if (text === undefined)
                    throw new Error("Missing final answer");
                return text;
            }
            finally {
                if (existing)
                    await client.call("process.stop", { instance_id });
            }
        };
        await run({ workspace, client, command, ask });
    }
    finally {
        if (!existing)
            await service.client?.call("kernel.stop", {}, 10000).catch(() => { });
        service.close();
    }
}
