import { createHash } from "node:crypto";
import {
  mkdir,
  open,
  readFile,
  rename,
  rm,
  writeFile,
} from "node:fs/promises";
import { dirname, join } from "node:path";

export const MAGIC = Buffer.from("LP01");
export const FORMAT_VERSION = 1;
export const HEADER_LEN = 32;
export const DIR_ENTRY_LEN = 24;
export const SECTION = {
  descriptor: 1,
  program: 2,
  prompts: 3,
  resources: 4,
  private: 5,
};
export const REQUIRED = 1;
const KNOWN_SECTIONS = new Set(Object.values(SECTION));

function u16(value) {
  const buf = Buffer.alloc(2);
  buf.writeUInt16LE(value);
  return buf;
}
function u32(value) {
  const buf = Buffer.alloc(4);
  buf.writeUInt32LE(value);
  return buf;
}
function u64(value) {
  const buf = Buffer.alloc(8);
  buf.writeBigUInt64LE(BigInt(value));
  return buf;
}

export function encodeArchive(files) {
  const names = Object.keys(files).sort();
  const parts = [u32(names.length)];
  for (const name of names) {
    assertSafePath(name);
    const path = Buffer.from(name, "utf8");
    const data = Buffer.isBuffer(files[name])
      ? files[name]
      : Buffer.from(String(files[name]), "utf8");
    parts.push(u16(path.length), path, u64(data.length), data);
  }
  return Buffer.concat(parts);
}

export function decodeArchive(buffer) {
  const files = {};
  if (buffer.length < 4) throw new Error("Archive is truncated");
  const count = buffer.readUInt32LE(0);
  let offset = 4;
  for (let i = 0; i < count; i += 1) {
    if (offset + 2 > buffer.length) throw new Error("Archive path is truncated");
    const pathLen = buffer.readUInt16LE(offset);
    offset += 2;
    if (offset + pathLen + 8 > buffer.length)
      throw new Error("Archive entry is truncated");
    const name = buffer.subarray(offset, offset + pathLen).toString("utf8");
    offset += pathLen;
    assertSafePath(name);
    const dataLen = Number(buffer.readBigUInt64LE(offset));
    offset += 8;
    if (offset + dataLen > buffer.length)
      throw new Error(`Archive payload is truncated: ${name}`);
    files[name] = buffer.subarray(offset, offset + dataLen);
    offset += dataLen;
  }
  if (offset !== buffer.length) throw new Error("Archive has trailing bytes");
  return files;
}

export function assertSafePath(name) {
  if (
    !name ||
    name.includes("\\") ||
    name.startsWith("/") ||
    name.split("/").some((part) => !part || part === "." || part === "..")
  ) {
    throw new Error(`Unsafe package path: ${name}`);
  }
}

export function publicDescriptor(descriptor) {
  const next = { ...descriptor };
  delete next.private;
  return next;
}

export function encodeLp(sections) {
  const directoryOffset = HEADER_LEN;
  const directoryLength = sections.length * DIR_ENTRY_LEN;
  let cursor = directoryOffset + directoryLength;
  const directory = [];
  const payloads = [];
  for (const section of sections) {
    const data = Buffer.isBuffer(section.data)
      ? section.data
      : Buffer.from(section.data);
    directory.push(
      Buffer.concat([
        u16(section.type),
        u16(section.flags),
        u64(cursor),
        u64(data.length),
        u32(0),
      ]),
    );
    payloads.push(data);
    cursor += data.length;
  }
  const header = Buffer.concat([
    MAGIC,
    u16(FORMAT_VERSION),
    u16(0),
    u32(sections.length),
    u64(directoryOffset),
    u64(directoryLength),
    u32(0),
  ]);
  return Buffer.concat([header, ...directory, ...payloads]);
}

function sectionsFromParts({
  descriptor,
  program,
  prompts,
  resources,
  privateConfig,
  extraSections = [],
}) {
  if (!descriptor?.id) throw new Error("Descriptor id is required");
  const sections = [
    {
      type: SECTION.descriptor,
      flags: REQUIRED,
      data: Buffer.from(JSON.stringify(publicDescriptor(descriptor)), "utf8"),
    },
    {
      type: SECTION.program,
      flags: REQUIRED,
      data: encodeArchive(program ?? {}),
    },
  ];
  if (prompts && Object.keys(prompts).length)
    sections.push({
      type: SECTION.prompts,
      flags: 0,
      data: encodeArchive(prompts),
    });
  if (resources && Object.keys(resources).length)
    sections.push({
      type: SECTION.resources,
      flags: 0,
      data: encodeArchive(resources),
    });
  if (privateConfig !== undefined)
    sections.push({
      type: SECTION.private,
      flags: 0,
      data: Buffer.from(JSON.stringify(privateConfig), "utf8"),
    });
  for (const extra of extraSections) sections.push(extra);
  return sections;
}

export function packLp(parts) {
  return encodeLp(sectionsFromParts(parts));
}

export function readLp(
  buffer,
  { loadProgram = false, loadPrompts = false, loadSections = false } = {},
) {
  if (buffer.length < HEADER_LEN) throw new Error("LP header is truncated");
  if (!buffer.subarray(0, 4).equals(MAGIC)) throw new Error("LP identifier is missing");
  const version = buffer.readUInt16LE(4);
  if (version !== FORMAT_VERSION)
    throw new Error(`Unsupported LP format version: ${version}`);
  const count = buffer.readUInt32LE(8);
  const directoryOffset = Number(buffer.readBigUInt64LE(12));
  const directoryLength = Number(buffer.readBigUInt64LE(20));
  if (directoryOffset !== HEADER_LEN)
    throw new Error("LP directory offset is invalid");
  if (directoryLength !== count * DIR_ENTRY_LEN)
    throw new Error("LP directory length is invalid");
  if (directoryOffset + directoryLength > buffer.length)
    throw new Error("LP directory is truncated");

  const sections = [];
  for (let i = 0; i < count; i += 1) {
    const base = directoryOffset + i * DIR_ENTRY_LEN;
    const type = buffer.readUInt16LE(base);
    const flags = buffer.readUInt16LE(base + 2);
    const offset = Number(buffer.readBigUInt64LE(base + 4));
    const length = Number(buffer.readBigUInt64LE(base + 12));
    if (offset + length > buffer.length)
      throw new Error(`LP section ${type} exceeds the file boundary`);
    const required = Boolean(flags & REQUIRED);
    if (required && !KNOWN_SECTIONS.has(type))
      throw new Error(`Unsupported required LP section: ${type}`);
    sections.push({
      type,
      flags,
      data: buffer.subarray(offset, offset + length),
    });
  }

  const required = new Set(
    sections.filter((section) => section.flags & REQUIRED).map((section) => section.type),
  );
  if (!required.has(SECTION.descriptor) || !required.has(SECTION.program))
    throw new Error("LP is missing a required section");

  const find = (type) => sections.find((section) => section.type === type);
  const descriptorSection = find(SECTION.descriptor);
  const descriptor = JSON.parse(descriptorSection.data.toString("utf8"));
  if (!descriptor?.id) throw new Error("LP descriptor is missing an id");

  const result = {
    descriptor,
    sections: sections.map(({ type, flags }) => ({ type, flags })),
  };
  if (loadProgram) result.program = decodeArchive(find(SECTION.program).data);
  const prompts = find(SECTION.prompts);
  if (loadPrompts && prompts) result.prompts = decodeArchive(prompts.data);
  const resources = find(SECTION.resources);
  if (resources) result.resources = decodeArchive(resources.data);
  const privateSection = find(SECTION.private);
  if (privateSection)
    result.privateConfig = JSON.parse(privateSection.data.toString("utf8"));
  if (descriptor.private !== undefined) result.descriptorPrivate = descriptor.private;
  if (loadSections) result.rawSections = sections;
  return result;
}

export function digest(buffer) {
  return createHash("sha256").update(buffer).digest("hex");
}

export async function writeLp(path, packed) {
  await mkdir(dirname(path), { recursive: true });
  await writeFile(path, packed);
}

export async function readLpFile(path, options) {
  return readLp(await readFile(path), options);
}

export function comparePrivateSources(parsed, label = "LP") {
  const descriptorPrivate = parsed.descriptorPrivate ?? parsed.descriptor?.private;
  const sectionPrivate = parsed.privateConfig;
  if (descriptorPrivate === undefined && sectionPrivate === undefined) return null;
  if (descriptorPrivate === undefined) return null;
  if (sectionPrivate === undefined) {
    return `${label}: private config exists only in the descriptor`;
  }
  if (JSON.stringify(descriptorPrivate) !== JSON.stringify(sectionPrivate)) {
    return `${label}: descriptor private config differs from the private section`;
  }
  return `${label}: private config is stored twice`;
}

export function replaceProgram(packed, program) {
  const parsed = readLp(packed, { loadSections: true });
  const sections = parsed.rawSections.map((section) =>
    section.type === SECTION.program
      ? { ...section, data: encodeArchive(program ?? {}) }
      : section,
  );
  return encodeLp(sections);
}

export function replacePublicDescriptor(packed, descriptor) {
  const parsed = readLp(packed, { loadSections: true });
  const next = publicDescriptor({ ...parsed.descriptor, ...descriptor, id: parsed.descriptor.id });
  const sections = parsed.rawSections.map((section) =>
    section.type === SECTION.descriptor
      ? { ...section, data: Buffer.from(JSON.stringify(next), "utf8") }
      : section,
  );
  return encodeLp(sections);
}

export function readableView(parsed) {
  const prompts = {};
  for (const [name, data] of Object.entries(parsed.prompts ?? {}))
    prompts[name] = Buffer.isBuffer(data) ? data.toString("utf8") : String(data);
  return {
    descriptor: publicDescriptor(parsed.descriptor),
    privateConfig: parsed.privateConfig ?? null,
    prompts,
    sections: parsed.sections,
  };
}

export function diffLp(before, after) {
  const left = readableView(before);
  const right = readableView(after);
  const changes = [];
  const walk = (prefix, a, b) => {
    const leftText = JSON.stringify(a);
    const rightText = JSON.stringify(b);
    if (leftText === rightText) return;
    if (
      a &&
      b &&
      typeof a === "object" &&
      typeof b === "object" &&
      !Array.isArray(a) &&
      !Array.isArray(b)
    ) {
      const keys = new Set([...Object.keys(a), ...Object.keys(b)]);
      for (const key of [...keys].sort()) walk(prefix ? `${prefix}.${key}` : key, a[key], b[key]);
      return;
    }
    changes.push({ path: prefix, before: a, after: b });
  };
  walk("descriptor", left.descriptor, right.descriptor);
  walk("privateConfig", left.privateConfig, right.privateConfig);
  walk("prompts", left.prompts, right.prompts);
  walk("sections", left.sections, right.sections);
  return changes;
}

export async function safeWriteLp(path, packed, expectedDigest) {
  const current = await readFile(path).catch((error) => {
    if (error.code === "ENOENT") return null;
    throw error;
  });
  if (expectedDigest && current && digest(current) !== expectedDigest) {
    throw new Error(`LP changed during edit: ${path}`);
  }
  const temp = `${path}.${process.pid}.${Date.now()}.tmp`;
  try {
    await writeFile(temp, packed);
    const verified = readLp(await readFile(temp), {
      loadProgram: true,
      loadPrompts: true,
    });
    if (!verified.descriptor?.id) throw new Error("Rewritten LP failed verification");
    if (current) {
      const backup = `${path}.${process.pid}.bak`;
      await rename(path, backup);
      try {
        await rename(temp, path);
        await rm(backup, { force: true });
      } catch (error) {
        await rename(backup, path).catch(() => {});
        throw error;
      }
    } else {
      await rename(temp, path);
    }
  } catch (error) {
    await rm(temp, { force: true }).catch(() => {});
    throw error;
  }
  const written = await readFile(path);
  if (digest(written) !== digest(packed))
    throw new Error(`LP write verification failed: ${path}`);
  return written;
}

export async function rewriteLp(path, update) {
  const packed = await readFile(path);
  const parsed = readLp(packed, {
    loadProgram: true,
    loadPrompts: true,
    loadSections: true,
  });
  const next = update(parsed) ?? parsed;
  const sections = parsed.rawSections.map((section) => {
    if (section.type === SECTION.descriptor && next.descriptor)
      return {
        ...section,
        data: Buffer.from(JSON.stringify(publicDescriptor(next.descriptor)), "utf8"),
      };
    if (section.type === SECTION.program && next.program)
      return { ...section, data: encodeArchive(next.program) };
    if (section.type === SECTION.prompts && next.prompts)
      return { ...section, data: encodeArchive(next.prompts) };
    if (section.type === SECTION.resources && next.resources)
      return { ...section, data: encodeArchive(next.resources) };
    if (section.type === SECTION.private && next.privateConfig !== undefined)
      return {
        ...section,
        data: Buffer.from(JSON.stringify(next.privateConfig), "utf8"),
      };
    return section;
  });
  if (
    next.privateConfig !== undefined &&
    !sections.some((section) => section.type === SECTION.private)
  ) {
    sections.push({
      type: SECTION.private,
      flags: 0,
      data: Buffer.from(JSON.stringify(next.privateConfig), "utf8"),
    });
  }
  const rewritten = encodeLp(sections);
  await safeWriteLp(path, rewritten, digest(packed));
  return rewritten;
}

export function platformId() {
  return `${process.platform}-${process.arch}`;
}

export function pluginFileName(id) {
  return `${id}.lp`;
}

export function cacheKey(id, hash) {
  return `${id.replaceAll("/", "_")}-${hash.slice(0, 16)}`;
}

export async function extractProgram(target, program) {
  for (const [name, data] of Object.entries(program)) {
    const path = join(target, name);
    await mkdir(dirname(path), { recursive: true });
    await writeFile(path, data);
  }
}

export function taggedTsEntry() {
  return {
    command: [{ program: "node" }, { package: "entry.js" }],
  };
}

export async function fsyncPath(path) {
  const handle = await open(path, "r+");
  try {
    await handle.sync();
  } finally {
    await handle.close();
  }
}
