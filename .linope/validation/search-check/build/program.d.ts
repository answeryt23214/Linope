import type { Capability, CapabilityContext } from "./types.js";
type CapabilityFactory = (name: string, context?: CapabilityContext) => Capability;
export declare function serveBound(capability: string, plugin: Record<string, unknown>): Promise<void>;
export declare function serve(factory?: CapabilityFactory, boundCapability?: string): Promise<void>;
export {};
