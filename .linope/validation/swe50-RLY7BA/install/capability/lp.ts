import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import type { JsonObject, ToolSchema } from "./types.js";

const MAGIC = Buffer.from("LP01");
const HEADER_LEN = 32;
const DIR_ENTRY_LEN = 24;

export interface LpDescriptor extends JsonObject {
  id: string;
  aliases?: string[];
  purpose?: string;
  module?: string;
  schemas?: ToolSchema[];
  resources?: unknown[];
  scheduling?: JsonObject;
  model?: JsonObject;
  desktop?: JsonObject;
  library?: boolean;
  process?: boolean;
}

function decodeArchive(buffer: Buffer): Record<string, Buffer> {
  const files: Record<string, Buffer> = {};
  const count = buffer.readUInt32LE(0);
  let offset = 4;
  for (let i = 0; i < count; i += 1) {
    const pathLen = buffer.readUInt16LE(offset);
    offset += 2;
    const name = buffer.subarray(offset, offset + pathLen).toString("utf8");
    offset += pathLen;
    const dataLen = Number(buffer.readBigUInt64LE(offset));
    offset += 8;
    files[name] = buffer.subarray(offset, offset + dataLen);
    offset += dataLen;
  }
  return files;
}

export function readLpBuffer(
  buffer: Buffer,
  options: { prompts?: boolean } = {},
): {
  descriptor: LpDescriptor;
  prompts: Record<string, string>;
  privateConfig: JsonObject;
} {
  if (buffer.length < HEADER_LEN || !buffer.subarray(0, 4).equals(MAGIC))
    throw new Error("LP identifier is missing");
  const count = buffer.readUInt32LE(8);
  const directoryOffset = Number(buffer.readBigUInt64LE(12));
  let descriptor: LpDescriptor | undefined;
  const prompts: Record<string, string> = {};
  let privateConfig: JsonObject = {};
  for (let i = 0; i < count; i += 1) {
    const base = directoryOffset + i * DIR_ENTRY_LEN;
    const type = buffer.readUInt16LE(base);
    const offset = Number(buffer.readBigUInt64LE(base + 4));
    const length = Number(buffer.readBigUInt64LE(base + 12));
    const data = buffer.subarray(offset, offset + length);
    if (type === 1)
      descriptor = JSON.parse(data.toString("utf8")) as LpDescriptor;
    if (type === 3 && options.prompts) {
      for (const [name, payload] of Object.entries(decodeArchive(data)))
        prompts[name] = payload.toString("utf8");
    }
    if (type === 5)
      privateConfig = JSON.parse(data.toString("utf8")) as JsonObject;
  }
  if (!descriptor?.id) throw new Error("LP descriptor is missing");
  if ("private" in descriptor) delete descriptor.private;
  return { descriptor, prompts, privateConfig };
}

function walk(
  directory: string,
  match: (name: string) => boolean,
  found: string[] = [],
) {
  if (!existsSync(directory)) return found;
  let entries;
  try {
    entries = readdirSync(directory, { withFileTypes: true });
  } catch {
    return found;
  }
  for (const entry of entries) {
    if (["node_modules", "dist", "build", ".git"].includes(entry.name))
      continue;
    const path = join(directory, entry.name);
    if (entry.isDirectory()) walk(path, match, found);
    else if (match(entry.name)) found.push(path);
  }
  return found;
}

function nearest(start: string, name: string): string | undefined {
  let current = start;
  for (let i = 0; i < 6; i += 1) {
    const candidate = join(current, name);
    if (existsSync(candidate)) return candidate;
    const parent = dirname(current);
    if (parent === current) break;
    current = parent;
  }
  return undefined;
}

let cache:
  | {
      descriptors: Map<string, LpDescriptor>;
      prompts: Map<string, Record<string, string>>;
      privateConfigs: Map<string, JsonObject>;
    }
  | undefined;

let boundPrivate: JsonObject | undefined;

export function bindPrivateConfig(value: JsonObject | undefined) {
  boundPrivate = value;
}

function remember(
  descriptors: Map<string, LpDescriptor>,
  prompts: Map<string, Record<string, string>>,
  privateConfigs: Map<string, JsonObject>,
  parsed: {
    descriptor: LpDescriptor;
    prompts: Record<string, string>;
    privateConfig: JsonObject;
  },
) {
  descriptors.set(parsed.descriptor.id, parsed.descriptor);
  for (const alias of parsed.descriptor.aliases ?? [])
    descriptors.set(alias, parsed.descriptor);
  prompts.set(parsed.descriptor.id, parsed.prompts);
  privateConfigs.set(parsed.descriptor.id, parsed.privateConfig);
}

function loadCatalog() {
  if (cache) return cache;
  const descriptors = new Map<string, LpDescriptor>();
  const prompts = new Map<string, Record<string, string>>();
  const privateConfigs = new Map<string, JsonObject>();
  const here = dirname(fileURLToPath(import.meta.url));
  const extracted = nearest(here, "descriptor.json");
  if (extracted) {
    const descriptor = JSON.parse(
      readFileSync(extracted, "utf8"),
    ) as LpDescriptor;
    if ("private" in descriptor) delete descriptor.private;
    descriptors.set(descriptor.id, descriptor);
    for (const alias of descriptor.aliases ?? [])
      descriptors.set(alias, descriptor);
  }
  const pluginDir = nearest(here, "plugins");
  if (pluginDir) {
    for (const name of readdirSync(pluginDir)) {
      if (!name.endsWith(".lp")) continue;
      remember(
        descriptors,
        prompts,
        privateConfigs,
        readLpBuffer(readFileSync(join(pluginDir, name)), { prompts: true }),
      );
    }
  }
  const sourceRoot =
    nearest(here, "capability") ??
    (existsSync(join(here, "..", "tools")) ? join(here, "..") : here);
  const capabilityRoot = existsSync(join(sourceRoot, "tools"))
    ? sourceRoot
    : existsSync(join(here, "..", "tools"))
      ? join(here, "..")
      : sourceRoot;
  for (const file of walk(capabilityRoot, (name) => name.endsWith(".lp"))) {
    const parsed = readLpBuffer(readFileSync(file), { prompts: true });
    if (parsed.descriptor.library || parsed.descriptor.process === false) {
      remember(descriptors, prompts, privateConfigs, parsed);
      continue;
    }
    if (!descriptors.has(parsed.descriptor.id))
      remember(descriptors, prompts, privateConfigs, parsed);
  }
  cache = { descriptors, prompts, privateConfigs };
  return cache;
}

export function descriptor(id: string): LpDescriptor {
  const found = loadCatalog().descriptors.get(id);
  if (!found) throw new Error(`Unknown capability: ${id}`);
  return found;
}

export function allDescriptors(): LpDescriptor[] {
  const seen = new Set<string>();
  const rows: LpDescriptor[] = [];
  for (const item of loadCatalog().descriptors.values()) {
    if (seen.has(item.id)) continue;
    seen.add(item.id);
    rows.push(item);
  }
  return rows;
}

export function schemas(id: string): ToolSchema[] {
  return descriptor(id).schemas ?? [];
}

export function toolPrompt(id: string): string {
  const catalog = loadCatalog();
  const item = catalog.descriptors.get(id);
  if (!item) return "";
  return catalog.prompts.get(item.id)?.["tool.md"] ?? "";
}

export function systemPrompt(id: string): string {
  const catalog = loadCatalog();
  const item = catalog.descriptors.get(id);
  if (!item) return "";
  const names = (item.system_prompts as string[] | undefined) ?? [];
  return names
    .map((name) => catalog.prompts.get(item.id)?.[name] ?? "")
    .filter(Boolean)
    .join("\n\n");
}

export function privateConfig(id?: string): JsonObject {
  if (boundPrivate) return boundPrivate;
  if (!id) {
    const local = allDescriptors().filter(
      (item) =>
        Array.isArray(item.provides) &&
        item.provides.includes("policy.resolve"),
    );
    if (local.length !== 1)
      throw new Error("Expected one local policy configuration");
    id = local[0].id;
  }
  return loadCatalog().privateConfigs.get(descriptor(id).id) ?? {};
}
