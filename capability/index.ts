import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { allDescriptors, descriptor } from "./lp.js";
import { schemas } from "./tools/schema.js";
import type { Capability, CapabilityContext } from "./types.js";

const require = createRequire(import.meta.url);
const root = dirname(fileURLToPath(import.meta.url));

type Loader = Capability["load"];

function loadModule(id: string): Record<string, unknown> {
  const item = descriptor(id);
  if (!item.module) throw new Error(`Unknown capability: ${id}`);
  const compiled = item.module.replace(/\.ts$/, ".js");
  return require(join(root, compiled)) as Record<string, unknown>;
}

export function createCapability(
  name: string,
  context: CapabilityContext = {},
): Capability {
  const plugin = loadModule(name);
  const pluginSchemas = schemas(name);
  if (typeof plugin.create === "function") {
    const created = (plugin.create as (ctx: CapabilityContext) => unknown)(context);
    if (typeof created === "function") {
      const loader = created as Loader & Pick<Capability, "dispose">;
      return {
        name,
        schemas: pluginSchemas,
        dispose: loader.dispose?.bind(loader),
        load: (kind, body, params = {}, dependencies = context) =>
          loader(kind, body, params, dependencies),
      };
    }
    const instance = created as { load: Loader };
    return {
      name,
      schemas: pluginSchemas,
      load: (kind, body) => instance.load(kind, body),
    };
  }
  const loader = plugin.load as Loader | undefined;
  if (!loader) throw new Error(`Unknown capability: ${name}`);
  return {
    name,
    schemas: pluginSchemas,
    load: (kind, body, params = {}, dependencies = context) =>
      loader(kind, body, params, dependencies),
  };
}

export function metadata(): Record<string, { schemas: Capability["schemas"] }> {
  return Object.fromEntries(
    allDescriptors().map((item) => [item.id, { schemas: item.schemas ?? [] }]),
  );
}

export * from "./types.js";
export {
  discover_model_cards,
  load_card,
  context_limit,
} from "./model/catalog.js";
export { TerminalService } from "./tools/agent_tools/terminal_tools/terminal_plugin.js";
export { SandboxFileAccess, resolve_policy } from "./sandbox/access.js";
export { createCommands } from "./sandbox/commands.js";
