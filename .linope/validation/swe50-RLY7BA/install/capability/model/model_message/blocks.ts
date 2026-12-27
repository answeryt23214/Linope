import { randomUUID } from "node:crypto";
import type { JsonObject } from "../../types.js";
const id = () => randomUUID().replaceAll("-", "");
export class TextBlock {
  readonly type = "text";
  readonly id = id();
  constructor(public text: string) {}
}
export class ThinkingBlock {
  readonly type = "thinking";
  readonly id = id();
  constructor(
    public thinking: string,
    public extra: JsonObject = {},
  ) {}
}
export class HintBlock {
  readonly type = "hint";
  readonly id = id();
  constructor(
    public hint: string | unknown[],
    public source: string | null = null,
  ) {}
}
export class Base64Source {
  readonly type = "base64";
  constructor(
    public data: string,
    public media_type: string,
  ) {}
}
export class URLSource {
  readonly type = "url";
  constructor(
    public url: string,
    public media_type: string,
  ) {}
}
export class DataBlock {
  readonly type = "data";
  readonly id = id();
  constructor(
    public source: Base64Source | URLSource,
    public name: string | null = null,
  ) {}
}
export enum ToolCallState {
  PENDING = "pending",
  ASKING = "asking",
  ALLOWED = "allowed",
  SUBMITTED = "submitted",
  FINISHED = "finished",
}
export enum ToolResultState {
  SUCCESS = "success",
  ERROR = "error",
  INTERRUPTED = "interrupted",
  DENIED = "denied",
  RUNNING = "running",
}
export class ToolCallBlock {
  readonly type = "tool_call";
  constructor(
    public id: string,
    public name: string,
    public input: string,
    public state = ToolCallState.PENDING,
    public suggested_rules: unknown[] = [],
  ) {}
}
export class ToolResultBlock {
  readonly type = "tool_result";
  constructor(
    public id: string,
    public name: string,
    public output: string | unknown[],
    public state = ToolResultState.RUNNING,
    public metadata: JsonObject = {},
  ) {}
}
