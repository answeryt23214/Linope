import { schemas as lpSchemas } from "../lp.js";
import type { ToolSchema } from "../types.js";
export function schemas(id: string): ToolSchema[] {
  return lpSchemas(id);
}
