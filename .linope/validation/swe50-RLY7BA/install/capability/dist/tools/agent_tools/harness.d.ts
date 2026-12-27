import type { Context } from "@deepseek-ai/cordis";
import type { LocalSubprocessRuntime } from "@deepseek-ai/dsh-subprocess-local";
import type { JsonObject } from "../../types.js";
export declare function subprocess(): Promise<LocalSubprocessRuntime>;
export declare function invoke<T>(name: "read" | "edit" | "apply_patch" | "grep" | "pwsh" | "glob" | "read_image" | "str_replace_editor" | "write", args: JsonObject, signal: AbortSignal | undefined, cwd: string, services: Record<string, unknown>, install: (ctx: Context) => void | Promise<void>, agent?: object): Promise<{
    value: Awaited<T>;
    render: () => string;
}>;
