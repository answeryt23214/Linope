import type { Message } from "../../types.js";
import type { JsonObject } from "../../../types.js";
export declare const row: (value: unknown) => JsonObject;
export declare const calls: (message: Message) => unknown[];
export declare const callId: (value: unknown) => string;
export declare function callMap(messages: Message[]): Map<string, [string, string]>;
export type Selection = (index: number, message: Message) => boolean;
export type Summary = (name: string, args: string, content: string) => string;
