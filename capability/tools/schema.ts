import metadata from "../metadata.json" with { type: "json" };
import type { ToolSchema } from "../types.js";
export function schemas(id: string): ToolSchema[] {
  return (
    (metadata as Record<string, { schemas: ToolSchema[] }>)[id]?.schemas || []
  );
}
