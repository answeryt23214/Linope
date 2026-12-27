import { object, type JsonObject } from "../../types.js";
export type Block =
  | { type: "text" | "reasoning"; text: string }
  | {
      type: "tool-call";
      name: string;
      arguments: unknown;
      id: string;
      index: number;
    }
  | {
      type: "tool-result";
      request_id: string;
      output: unknown;
      is_error: boolean;
    };
export class TextBlock {
  readonly type = "text" as const;
  constructor(public text = "") {}
}
export class ReasoningBlock {
  readonly type = "reasoning" as const;
  constructor(public text = "") {}
}
export class ToolCallBlock {
  readonly type = "tool-call" as const;
  arguments: unknown;
  constructor(
    public name = "",
    args: unknown = null,
    public id = "",
    public index = 0,
  ) {
    this.arguments = args;
  }
}
export class ToolResultBlock {
  readonly type = "tool-result" as const;
  constructor(
    public request_id = "",
    public output: unknown = null,
    public is_error = false,
  ) {}
}
export class ModelTurn {
  constructor(
    public blocks: Block[] = [],
    public finish_reason = "stop",
    public usage?: Record<string, number>,
  ) {}
  text() {
    return this.blocks
      .filter((block): block is TextBlock => block.type === "text")
      .map((block) => block.text)
      .filter(Boolean)
      .join("\n");
  }
  tool_calls() {
    return this.blocks.filter(
      (block): block is ToolCallBlock => block.type === "tool-call",
    );
  }
  to_payload(): JsonObject {
    return {
      type: "model_turn",
      blocks: this.blocks,
      finish_reason: this.finish_reason,
      ...(this.usage ? { usage: this.usage } : {}),
    };
  }
}
export function block_from_payload(raw: unknown): Block | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const row = object(raw);
  switch (row.type) {
    case "text":
      return new TextBlock(String(row.text ?? ""));
    case "reasoning":
      return new ReasoningBlock(String(row.text ?? ""));
    case "tool-call":
      return new ToolCallBlock(
        String(row.name ?? ""),
        row.arguments,
        String(row.id ?? ""),
        Number(row.index ?? 0),
      );
    case "tool-result":
      return new ToolResultBlock(
        String(row.request_id ?? ""),
        row.output,
        Boolean(row.is_error),
      );
    default:
      return null;
  }
}
export function rpc_from_turn(turn: ModelTurn): JsonObject {
  const calls = turn.tool_calls();
  if (!calls.length) {
    return {
      jsonrpc: "2.0",
      result: { role: "assistant", content: turn.text() },
    };
  }
  return {
    jsonrpc: "2.0",
    method: "resource.operate",
    params: {
      calls: calls.map((call) => ({
        tool_call_id: call.id,
        method: "resource.operate",
        params: {
          capability: call.name,
          operation: "call",
          arguments: call.arguments,
          tool_call_id: call.id,
        },
      })),
    },
  };
}

export function turn_from_payload(raw: unknown): ModelTurn | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const row = object(raw);
  if (row.type !== "model_turn") return null;
  return new ModelTurn(
    (Array.isArray(row.blocks) ? row.blocks : [])
      .map(block_from_payload)
      .filter((b): b is Block => b !== null),
    String(row.finish_reason ?? "stop"),
    row.usage as Record<string, number> | undefined,
  );
}
