import { type CapabilityContext, type JsonObject } from "../../../types.js";
/** Owns only terminals created by this instance; allocate one instance per caller. */
export declare class TerminalService {
    private context;
    private sessions;
    private focused;
    constructor(context: CapabilityContext);
    private get;
    private snapshot;
    call(action: string, args?: JsonObject, signal?: AbortSignal): Promise<JsonObject>;
    private stop;
    close(): Promise<void>;
}
export declare function load(kind: string, body: unknown, _params?: JsonObject, context?: CapabilityContext): Promise<string>;
export declare const PLUGIN_NAME = "terminal";
export declare const PLUGIN_VERSION = "1.0";
