import { canonical } from "../../access.js";
import type { JsonObject } from "../../../types.js";
export declare const canonical_path: typeof canonical;
export declare function writable_roots(policy: JsonObject): Promise<string[]>;
export declare const PLUGIN_NAME = "sandbox_roots";
export declare const PLUGIN_VERSION = "1.0";
