import { readFileSync } from "node:fs";
import { KernelClient } from "./file_system/client.js";
import { ProcessAdapter, factoryFromPlugin } from "./process_adapter.js";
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
    const opened = JSON.parse(readFileSync(0, "utf8"));
    if (!opened.credential || !opened.epoch || !Number.isInteger(opened.port))
        throw new Error("Invalid startup credential");
    const client = new KernelClient();
    await client.connect(opened.port, opened.epoch);
    const hello = (await client.call("hello", {
        protocol: 2,
        role: "capability",
        credential: opened.credential,
    }));
    const adapter = new ProcessAdapter(capability, client, hello, resolved);
    try {
        await adapter.serve();
    }
    finally {
        client.close();
        await adapter.dispose();
    }
}
if (import.meta.main)
    await serve();
