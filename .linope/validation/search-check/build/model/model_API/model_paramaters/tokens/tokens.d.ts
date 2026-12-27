import type { JsonObject } from "../../../../types.js";
export declare const DEFAULT_IMAGE_TOKEN_COST = 1500;
export declare function estimate_text_tokens_rough(text: string): number;
export declare function estimate_image_tokens(message: JsonObject, cost?: number): number;
export declare function estimate_message_tokens_rough(message: JsonObject, estimate?: typeof estimate_text_tokens_rough): number;
export declare function estimate_messages_tokens_rough(messages: JsonObject[], text?: typeof estimate_text_tokens_rough, image?: typeof estimate_image_tokens): number;
export declare function estimate_tool_tokens_rough(tools: JsonObject[]): number;
