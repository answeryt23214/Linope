import { existsSync, readFileSync, readdirSync, type Dirent } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import type { Plugin } from "vite";

const VIRTUAL_ID = "virtual:capability-desktops";
const RESOLVED_ID = `\0${VIRTUAL_ID}`;
const FILE_PREFIX = "virtual:capability-desktop/";
const SKIP = new Set(["node_modules", "__pycache__", ".git", "dist", "build", ".venv"]);

function findDesktops(directory: string, found: string[] = []): string[] {
  let entries: Dirent[];
  try {
    entries = readdirSync(directory, { withFileTypes: true });
  } catch {
    return found;
  }
  for (const entry of entries) {
    if (SKIP.has(entry.name)) continue;
    const full = path.join(directory, entry.name);
    if (entry.isDirectory()) {
      findDesktops(full, found);
      continue;
    }
    if (entry.isFile() && entry.name === "desktop.tsx") found.push(full);
  }
  return found;
}

function lpFiles(directory: string): string[] {
  try {
    return readdirSync(directory)
      .filter((name) => name.endsWith(".lp"))
      .map((name) => path.join(directory, name));
  } catch {
    return [];
  }
}

function publishedDescriptors(): string[] {
  const plugins = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "plugins");
  return lpFiles(plugins);
}

function capabilityManifest(desktopFile: string): string {
  const directory = path.dirname(desktopFile);
  const candidates = [
    ...lpFiles(directory),
    ...lpFiles(path.join(directory, "..")),
    ...publishedDescriptors(),
  ];
  return candidates.find((file) => existsSync(file) && readCapabilityName(file)) ?? "";
}

function capabilityName(desktopFile: string): string {
  const manifest = capabilityManifest(desktopFile);
  return manifest ? readCapabilityName(manifest) : "";
}

function readLpDescriptor(file: string): {
  desktop?: { capability?: unknown };
  id?: unknown;
} {
  const buffer = readFileSync(file);
  if (buffer.length < 32 || buffer.subarray(0, 4).toString() !== "LP01")
    throw new Error("LP identifier is missing");
  const count = buffer.readUInt32LE(8);
  const directoryOffset = Number(buffer.readBigUInt64LE(12));
  for (let i = 0; i < count; i += 1) {
    const base = directoryOffset + i * 24;
    const type = buffer.readUInt16LE(base);
    const offset = Number(buffer.readBigUInt64LE(base + 4));
    const length = Number(buffer.readBigUInt64LE(base + 12));
    if (type === 1)
      return JSON.parse(buffer.subarray(offset, offset + length).toString("utf8")) as {
        desktop?: { capability?: unknown };
        id?: unknown;
      };
  }
  throw new Error("LP descriptor is missing");
}

function readCapabilityName(file: string): string {
  try {
    const parsed = readLpDescriptor(file);
    if (typeof parsed.desktop?.capability === "string")
      return parsed.desktop.capability.trim();
    return "";
  } catch {
    return "";
  }
}

function readAppId(desktopFile: string): string {
  const source = readFileSync(desktopFile, "utf8");
  const match = source.match(/export\s+const\s+appId\s*=\s*["']([^"']+)["']/);
  const appId = match?.[1]?.trim() ?? "";
  if (!appId.includes(":")) {
    throw new Error(`desktop.tsx 需要导出 appId，形如 file:文件：${desktopFile}`);
  }
  return appId;
}

function readIntroduction(desktopFile: string): { summary: string; detail: string } {
  const file = path.join(path.dirname(desktopFile), "introduction.md");
  if (!existsSync(file)) {
    throw new Error(`缺少 introduction.md：${path.dirname(desktopFile)}`);
  }
  const paragraphs = readFileSync(file, "utf8")
    .split(/\n\s*\n/)
    .map((paragraph) => paragraph.trim())
    .filter((paragraph) => paragraph.length > 0);
  const summary = paragraphs[0] ?? "";
  const detail = paragraphs.slice(1).join("\n\n");
  if (!summary || !detail) {
    throw new Error(`introduction.md 需要第一段摘要和后续说明：${file}`);
  }
  return { summary, detail };
}

function capabilityDesktops(capabilityRoot: string): Plugin {
  const files = () => findDesktops(capabilityRoot).sort();
  return {
    name: "capability-desktops",
    resolveId(id) {
      if (id === VIRTUAL_ID) return RESOLVED_ID;
      if (!id.startsWith(FILE_PREFIX)) return;
      return files()[Number(id.slice(FILE_PREFIX.length))];
    },
    load(id) {
      if (id !== RESOLVED_ID) return null;
      const found = files();
      const seen = new Set<string>();
      const introductions = found.map((file) => {
        this.addWatchFile(file);
        this.addWatchFile(path.join(path.dirname(file), "introduction.md"));
        const manifest = capabilityManifest(file);
        if (manifest) this.addWatchFile(manifest);
        const appId = readAppId(file);
        if (seen.has(appId)) throw new Error(`重复的 appId：${appId}`);
        seen.add(appId);
        return { appId, ...readIntroduction(file) };
      });
      const imports = found
        .map((_, index) => `import * as desk${index} from ${JSON.stringify(`${FILE_PREFIX}${index}`)};`)
        .join("\n");
      const entries = found.map((_, index) => `  [desk${index}.appId]: desk${index}.default,`).join("\n");
      const loops = found.flatMap((file, index) => {
        const name = capabilityName(file);
        return name ? [`  [desk${index}.appId]: ${JSON.stringify(name)},`] : [];
      });
      const introductionEntries = introductions
        .map(
          (item) =>
            `  ${JSON.stringify(item.appId)}: { summary: ${JSON.stringify(item.summary)}, detail: ${JSON.stringify(item.detail)} },`,
        )
        .join("\n");
      return `${imports}\nexport const desktops = {\n${entries}\n};\nexport const loops = {\n${loops.join("\n")}\n};\nexport const introductions = {\n${introductionEntries}\n};\n`;
    },
    configureServer(server) {
      server.watcher.add(capabilityRoot);
      const reload = (file: string) => {
        const base = path.basename(file);
        if (base !== "desktop.tsx" && !base.endsWith(".lp") && base !== "introduction.md") return;
        const mod = server.moduleGraph.getModuleById(RESOLVED_ID);
        if (!mod) return;
        server.moduleGraph.invalidateModule(mod);
        server.ws.send({ type: "full-reload" });
      };
      server.watcher.on("add", reload);
      server.watcher.on("unlink", reload);
      server.watcher.on("change", reload);
    },
  };
}

export { capabilityDesktops };
