import { join } from "node:path";
import { readFileSync } from "node:fs";
import { KernelClient } from "./file_system/client.js";
import { ProcessAdapter, factoryFromPlugin, } from "./process_adapter.js";
export async function serveBound(capability, plugin) {
    await serve(factoryFromPlugin(capability, plugin), capability);
}
export async function serve(factory, boundCapability) {
    const capability = boundCapability ?? process.argv[2];
    if (!capability) {
        process.stderr.write("usage: program <capability>\n");
        process.exit(2);
    }
    const major = Number(process.versions.node.split(".")[0]);
    if (!Number.isInteger(major) || major < 24) {
        process.stderr.write("Node.js 24 or newer is required\n");
        process.exit(2);
    }
    const resolved = factory ?? (await import("./index.js")).createCapability;
    const bootstrap = process.env.LINOPE_BOOTSTRAP;
    if (!bootstrap) {
        process.stderr.write("LINOPE_BOOTSTRAP is required\n");
        process.exit(2);
    }
    const opened = JSON.parse(readFileSync(bootstrap, "utf8"));
    if (!opened.credential ||
        !opened.root ||
        !opened.epoch ||
        opened.transport !== "file_system") {
        process.stderr.write("bootstrap payload is incomplete\n");
        process.exit(2);
    }
    const client = new KernelClient();
    await client.connect(opened.root, opened.epoch);
    const hello = (await client.call("hello", {
        protocol: 2,
        role: "capability",
        credential: opened.credential,
    }));
    const adapter = new ProcessAdapter(capability, client, hello, resolved);
    delete process.env.LINOPE_BOOTSTRAP;
    const watchdog = setInterval(() => {
        try {
            const info = JSON.parse(readFileSync(join(opened.root, "..", "kernel.json"), "utf8"));
            if (info.epoch !== opened.epoch)
                throw new Error("kernel changed");
            process.kill(info.pid, 0);
        }
        catch {
            void adapter.dispose();
        }
    }, 3000);
    try {
        await adapter.serve();
    }
    finally {
        clearInterval(watchdog);
        await adapter.dispose();
    }
}
if (import.meta.main)
    await serve();
