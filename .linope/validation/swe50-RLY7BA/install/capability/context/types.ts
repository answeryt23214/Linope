import type { JsonObject } from "../types.js";
export type Message = JsonObject;
export type Predicate = (message: Message) => boolean;
export type Boundary = (messages: Message[], index: number) => number;
export type Anchor = (
  messages: Message[],
  index: number,
  head: number,
) => number;
