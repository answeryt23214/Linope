import type { Message } from "../../types.js";
import { type Selection } from "./common.js";
export declare const IMAGE_TYPES: Set<string>;
interface Options {
    placeholder?: string;
    stale_sidecar_keys?: string[];
}
export declare function replace_image_parts(messages: Message[], options: Options & {
    should_replace: Selection;
}): Message[];
export declare function strip_historical_media(messages: Message[], options?: Options): Message[];
export {};
