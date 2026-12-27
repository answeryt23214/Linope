import { mkdir, readdir, readFile, symlink } from "node:fs/promises";
import { existsSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import {
  comparePrivateSources,
  digest,
  diffLp,
  packLp,
  platformId,
  pluginFileName,
  publicDescriptor,
  readLp,
  readLpFile,
  replaceProgram,
  rewriteLp,
  safeWriteLp,
  taggedTsEntry,
  writeLp,
} from "./lp.mjs";

const capabilityRoot = fileURLToPath(new URL("../", import.meta.url));
const repoRoot = resolve(capabilityRoot, "..");
const distRoot = join(capabilityRoot, "dist");
const outputRoot = join(repoRoot, "plugins");
const SKIP = new Set([
  "node_modules",
  "dist",
  "build",
  "__pycache__",
  ".lp-cache",
]);

function argValue(flag) {
  const index = process.argv.indexOf(flag);
  if (index < 0) return undefined;
  return process.argv[index + 1];
}

async function* walk(directory) {
  for (const entry of await readdir(directory, { withFileTypes: true })) {
    if (SKIP.has(entry.name)) continue;
    const path = join(directory, entry.name);
    if (entry.isDirectory()) yield* walk(path);
    else yield path;
  }
}

async function declarations() {
  const found = [];
  for await (const file of walk(capabilityRoot)) {
    if (file.endsWith(".lp.json")) found.push(file);
  }
  return found.sort();
}

async function sourcePackages() {
  const found = [];
  for await (const file of walk(capabilityRoot)) {
    if (file.endsWith(".lp")) found.push(file);
  }
  return found.sort();
}

function compiledPath(modulePath) {
  return modulePath.replace(/\.ts$/, ".js");
}

async function collectImports(entry, files) {
  const pending = [entry];
  while (pending.length) {
    const current = pending.pop();
    if (files.has(current)) continue;
    let source;
    try {
      source = await readFile(join(distRoot, current), "utf8");
    } catch {
      throw new Error(`Missing compiled module: ${current}`);
    }
    files.set(current, source);
    const specs = [
      ...source.matchAll(/(?:from|import)\s+["'](\.[^"']+)["']/g),
      ...source.matchAll(/new URL\(\s*["'](\.[^"']+)["']/g),
    ].map((match) => match[1]);
    for (const spec of specs) {
      const resolved = resolve(dirname(join(distRoot, current)), spec);
      const rel = relative(distRoot, resolved).replaceAll("\\", "/");
      if (rel.startsWith("..") || rel === "index.js") continue;
      if (rel.endsWith(".json") || rel.endsWith(".md")) {
        try {
          files.set(rel, await readFile(resolved));
        } catch {
          /* optional companion file */
        }
        continue;
      }
      pending.push(rel);
    }
  }
}

async function promptFiles(declaration, declarationFile) {
  const prompts = {};
  const folder = dirname(declarationFile);
  if (declaration.tool_prompt) {
    prompts["tool.md"] = await readFile(
      join(folder, declaration.tool_prompt),
      "utf8",
    );
  }
  for (const name of declaration.system_prompts ?? []) {
    const file = declaration.system_files?.[name];
    if (!file)
      throw new Error(`${declaration.id} is missing system prompt ${name}`);
    prompts[name] = await readFile(join(capabilityRoot, file), "utf8");
  }
  return prompts;
}

function entrySource(declaration) {
  const modulePath = compiledPath(declaration.module);
  return `import { serveBound } from "./program.js";
import * as plugin from "./${modulePath}";
await serveBound(${JSON.stringify(declaration.id)}, plugin);
`;
}

function isLibrary(descriptor) {
  return descriptor.library === true || descriptor.process === false;
}

function isTsPackage(descriptor) {
  return (
    typeof descriptor.module === "string" && descriptor.module.endsWith(".ts")
  );
}

async function tsProgram(descriptor) {
  if (!descriptor.module) throw new Error(`${descriptor.id} is missing module`);
  const files = new Map();
  await collectImports("program.js", files);
  await collectImports("process_adapter.js", files);
  await collectImports(compiledPath(descriptor.module), files);
  files.set("entry.js", entrySource(descriptor));
  return Object.fromEntries(files);
}

function importedDescriptor(declaration) {
  const descriptor = {
    ...declaration,
    platform: declaration.platform ?? platformId(),
    package_version: declaration.package_version ?? "1",
    runtime: declaration.runtime ?? { shared: "node", min_version: "24" },
    entry: declaration.entry ?? taggedTsEntry(),
  };
  delete descriptor.tool_prompt;
  delete descriptor.system_files;
  delete descriptor.private;
  if (!isLibrary(declaration)) {
    delete descriptor.library;
    delete descriptor.process;
  }
  return descriptor;
}

async function inspectTarget(target) {
  if (!target) throw new Error("LP path is required for --inspect");
  const parsed = readLp(await readFile(target), { loadPrompts: true });
  console.log(
    JSON.stringify(
      {
        descriptor: publicDescriptor(parsed.descriptor),
        privateConfig: parsed.privateConfig ?? null,
        prompts: Object.fromEntries(
          Object.entries(parsed.prompts ?? {}).map(([name, data]) => [
            name,
            Buffer.from(data).toString("utf8"),
          ]),
        ),
        sections: parsed.sections,
      },
      null,
      2,
    ),
  );
}

async function prepareSharedModules() {
  const source = join(capabilityRoot, "node_modules");
  if (!existsSync(source)) return;
  const cacheRoot = join(repoRoot, ".lp-cache");
  await mkdir(cacheRoot, { recursive: true });
  const target = join(cacheRoot, "node_modules");
  if (existsSync(target)) return;
  await symlink(
    source,
    target,
    process.platform === "win32" ? "junction" : "dir",
  );
}

async function importDeclarations() {
  const files = await declarations();
  if (!files.length) throw new Error("Missing LP declarations");
  const imported = [];
  for (const file of files) {
    const declaration = JSON.parse(await readFile(file, "utf8"));
    if (!declaration.id) throw new Error(`${file} needs id`);
    const packedExisting = join(outputRoot, pluginFileName(declaration.id));
    if (existsSync(packedExisting)) {
      const current = await readLpFile(packedExisting, { loadPrompts: true });
      const mismatch = comparePrivateSources(current, packedExisting);
      if (mismatch && mismatch.includes("differs")) throw new Error(mismatch);
    }
    const library = isLibrary(declaration);
    const program = library
      ? { "library.txt": `${declaration.id}\n` }
      : await tsProgram(declaration);
    const prompts = library ? {} : await promptFiles(declaration, file);
    const packed = packLp({
      descriptor: importedDescriptor(declaration),
      program,
      prompts,
      privateConfig: declaration.private,
    });
    const verified = readLp(packed, { loadProgram: true, loadPrompts: true });
    if (verified.descriptor.id !== declaration.id)
      throw new Error(`Packed descriptor mismatch: ${declaration.id}`);
    if (verified.descriptor.private !== undefined)
      throw new Error(
        `${declaration.id} leaked private config into the descriptor`,
      );
    const output = join(dirname(file), pluginFileName(declaration.id));
    await writeLp(output, packed);
    imported.push({
      id: declaration.id,
      output,
      library,
      hash: digest(packed),
    });
  }
  console.log(`Imported ${imported.length} LP originals`);
  for (const item of imported)
    console.log(
      `${item.id} ${item.library ? "library" : "process"} ${item.hash.slice(0, 12)}`,
    );
}

async function publishPackages() {
  const packages = await sourcePackages();
  if (!packages.length) throw new Error("No versioned LP originals were found");
  await mkdir(outputRoot, { recursive: true });
  const published = [];
  const libraries = [];
  const ids = new Set();
  for (const file of packages) {
    const original = await readFile(file);
    const parsed = readLp(original, { loadProgram: true, loadPrompts: true });
    const mismatch = comparePrivateSources(parsed, file);
    if (mismatch && mismatch.includes("differs")) throw new Error(mismatch);
    if (parsed.descriptor.private !== undefined)
      throw new Error(`${file} still stores private config in the descriptor`);
    const { id } = parsed.descriptor;
    if (!id || ids.has(id))
      throw new Error(`Missing or duplicate plugin id: ${id}`);
    ids.add(id);
    if (isLibrary(parsed.descriptor)) {
      libraries.push(parsed.descriptor.id);
      continue;
    }
    let next = original;
    if (isTsPackage(parsed.descriptor)) {
      next = replaceProgram(original, await tsProgram(parsed.descriptor));
    }
    const output = join(outputRoot, pluginFileName(parsed.descriptor.id));
    await writeLp(output, next);
    published.push({
      id: parsed.descriptor.id,
      output,
      hash: digest(next),
    });
  }
  if (published.length + libraries.length !== packages.length)
    throw new Error("Incomplete package manifest");
  await prepareSharedModules();
  const expected = new Set(published.map((item) => pluginFileName(item.id)));
  for (const name of await readdir(outputRoot)) {
    if (name.endsWith(".lp") && !expected.has(name))
      throw new Error(`Unexpected LP in release directory: ${name}`);
  }
  console.log(`Published ${published.length} LP plugins into ${outputRoot}`);
  for (const item of published)
    console.log(`${item.id} ${item.hash.slice(0, 12)}`);
}

async function createPackage() {
  const target = argValue("--create");
  const descriptorFile = argValue("--descriptor");
  if (!target || !descriptorFile)
    throw new Error("--create requires a target path and --descriptor");
  const descriptor = JSON.parse(await readFile(descriptorFile, "utf8"));
  const programDir = argValue("--program");
  const program = {};
  if (programDir) {
    for await (const file of walk(programDir)) {
      program[relative(programDir, file).replaceAll("\\", "/")] =
        await readFile(file);
    }
  }
  const packed = packLp({
    descriptor,
    program,
    privateConfig: descriptor.private,
  });
  await mkdir(dirname(resolve(target)), { recursive: true });
  await writeLp(target, packed);
  console.log(`Created ${target}`);
}

async function diffPackages() {
  const left = argValue("--diff");
  const right = process.argv[process.argv.indexOf("--diff") + 2];
  if (!left || !right) throw new Error("--diff requires two LP paths");
  const changes = diffLp(
    await readLpFile(left, { loadPrompts: true }),
    await readLpFile(right, { loadPrompts: true }),
  );
  console.log(JSON.stringify(changes, null, 2));
}

async function setDescriptor() {
  const target = argValue("--set");
  const descriptorFile = argValue("--descriptor");
  if (!target || !descriptorFile)
    throw new Error("--set requires an LP path and --descriptor");
  const before = await readFile(target);
  const parsed = readLp(before, { loadPrompts: true });
  const incoming = JSON.parse(await readFile(descriptorFile, "utf8"));
  const nextDescriptor = publicDescriptor({
    ...parsed.descriptor,
    ...incoming,
  });
  const preview = packLp({
    descriptor: nextDescriptor,
    program: (await readLpFile(target, { loadProgram: true })).program,
    prompts: parsed.prompts,
    resources: parsed.resources,
    privateConfig: incoming.private ?? parsed.privateConfig,
  });
  console.log(
    JSON.stringify(
      diffLp(parsed, readLp(preview, { loadPrompts: true })),
      null,
      2,
    ),
  );
  await rewriteLp(target, (current) => {
    current.descriptor = nextDescriptor;
    if (incoming.private !== undefined)
      current.privateConfig = incoming.private;
    return current;
  });
}

async function replaceProgramCommand() {
  const target = argValue("--replace-program");
  const programDir = argValue("--program");
  if (!target || !programDir)
    throw new Error("--replace-program requires an LP path and --program");
  const original = await readFile(target);
  const program = {};
  for await (const file of walk(programDir)) {
    program[relative(programDir, file).replaceAll("\\", "/")] =
      await readFile(file);
  }
  const next = replaceProgram(original, program);
  const before = readLp(original, { loadPrompts: true });
  const after = readLp(next, { loadPrompts: true });
  const changes = diffLp(before, after);
  if (changes.length)
    throw new Error("Program replacement changed a non-program section");
  await safeWriteLp(target, next, digest(original));
  console.log(`Replaced program in ${target}`);
}

async function verifyPackage() {
  const target = argValue("--verify");
  if (!target) throw new Error("--verify requires an LP path");
  const parsed = await readLpFile(target, {
    loadProgram: true,
    loadPrompts: true,
  });
  const mismatch = comparePrivateSources(parsed, target);
  if (mismatch && mismatch.includes("differs")) throw new Error(mismatch);
  if (parsed.descriptor.private !== undefined)
    throw new Error("Private config must not appear in the public descriptor");
  console.log(`Verified ${parsed.descriptor.id}`);
}

if (process.argv.includes("--inspect")) {
  await inspectTarget(argValue("--inspect"));
  process.exit(0);
}
if (process.argv.includes("--diff")) {
  await diffPackages();
  process.exit(0);
}
if (process.argv.includes("--verify")) {
  await verifyPackage();
  process.exit(0);
}
if (process.argv.includes("--create")) {
  await createPackage();
  process.exit(0);
}
if (process.argv.includes("--set")) {
  await setDescriptor();
  process.exit(0);
}
if (process.argv.includes("--replace-program")) {
  await replaceProgramCommand();
  process.exit(0);
}
if (process.argv.includes("--import")) {
  await importDeclarations();
  process.exit(0);
}

await publishPackages();
