import { type JsonObject } from "../../../types.js";
export declare function render_policy_context(policy: JsonObject): string;
export declare class SandboxPolicy {
    readonly options: {
        canonical_path?: (s: string) => string | Promise<string>;
        effective_mode?: (events: JsonObject[]) => string | null;
        mode?: string;
        workspace_root?: string;
        scope?: string;
    };
    constructor(options?: {
        canonical_path?: (s: string) => string | Promise<string>;
        effective_mode?: (events: JsonObject[]) => string | null;
        mode?: string;
        workspace_root?: string;
        scope?: string;
    });
    resolve(request?: JsonObject): Promise<JsonObject>;
    render(request?: JsonObject): Promise<string>;
}
export declare const build_policy: (options: ConstructorParameters<typeof SandboxPolicy>[0]) => SandboxPolicy;
export declare const PLUGIN_NAME = "sandbox_policy";
export declare const PLUGIN_VERSION = "1.0";
