import type { Message } from "../../types.js";
export declare function serialize_turns(messages: Message[], o: {
    redactor: (s: string) => string;
    think_stripper: (s: string) => string;
    image_labeler: (part: Message) => string;
    content_max_chars?: number;
    content_head_chars?: number;
    content_tail_chars?: number;
    tool_args_max_chars?: number;
    tool_args_head_chars?: number;
}): string;
