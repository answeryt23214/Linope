import type { Capability, CapabilityContext } from "./types.js";
export declare function createCapability(name: string, context?: CapabilityContext): Capability;
export declare function metadata(): Record<string, {
    schemas: Capability["schemas"];
}>;
export * from "./types.js";
export { discover_model_cards, load_card, context_limit, } from "./model/catalog.js";
export { TerminalService } from "./tools/agent_tools/terminal_tools/terminal_plugin.js";
export { SandboxFileAccess, resolve_policy } from "./sandbox/access.js";
export { createCommands } from "./sandbox/commands.js";
