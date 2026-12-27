import { readFileSync } from "node:fs";
import { KernelClient } from "./file_system/client.js";
import type { HelloResult } from "./file_system/protocol.js";
import { ProcessAdapter, factoryFromPlugin } from "./process_adapter.js";
import type { Capability, CapabilityContext } from "./types.js";

type CapabilityFactory = (
  name: string,
  context?: CapabilityContext,
) => Capability;

export async function serveBound(
  capability: string,
  plugin: Record<string, unknown>,
) {
  await serve(factoryFromPlugin(capability, plugin), capability);
}

export async function serve(
  factory?: CapabilityFactory,
  boundCapability?: string,
) {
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
  const opened = JSON.parse(readFileSync(0, "utf8")) as {
    port: number;
    credential: string;
    epoch: string;
  };
  if (!opened.credential || !opened.epoch || !Number.isInteger(opened.port))
    throw new Error("Invalid startup credential");
  const client = new KernelClient();
  await client.connect(opened.port, opened.epoch);
  const hello = (await client.call("hello", {
    protocol: 2,
    role: "capability",
    credential: opened.credential,
  })) as HelloResult;
  const adapter = new ProcessAdapter(capability, client, hello, resolved);
  try {
    await adapter.serve();
  } finally {
    client.close();
    await adapter.dispose();
  }
}

if (import.meta.main) await serve();
