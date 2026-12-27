import { TerminalService } from "./terminal_plugin.js";
import type { CapabilityContext, JsonObject } from "../../../types.js";
export declare function serviceFor(owner: string, context: CapabilityContext): TerminalService;
export declare function load(kind: string, body: unknown, _params?: JsonObject, context?: CapabilityContext): Promise<JsonObject>;
export declare function dispose(owner: string): void;
export declare const PLUGIN_NAME = "terminal_service";
export declare const PLUGIN_VERSION = "1.0";
