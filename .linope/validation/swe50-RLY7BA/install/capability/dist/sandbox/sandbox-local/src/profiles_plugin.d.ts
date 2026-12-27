import type { JsonObject } from "../../../types.js";
export declare function bwrap_profile_args(policy: JsonObject): string[];
export declare function landlock_profile_args(policy: JsonObject): string[];
export declare function seatbelt_profile_args(policy: JsonObject): Promise<string[]>;
export declare const PLUGIN_NAME = "sandbox_profiles";
export declare const PLUGIN_VERSION = "1.0";
