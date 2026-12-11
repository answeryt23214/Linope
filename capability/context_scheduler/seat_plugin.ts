import {
  DependencyUnavailable,
  object,
  type JsonObject,
  type CapabilityContext,
} from "../types.js";
import { model_body } from "./compose.js";
import { turn_from_payload } from "../model/model_runtime/blocks.js";
export function memory(page: unknown): [string, JsonObject[]] {
  const raw = object(page),
    data = raw.memory ? object(raw.memory) : raw;
  const rows = Array.isArray(data.items) ? data.items.map(object) : [];
  return [
    String(
      data.system ||
        rows.find((r) => r.real === "system" || r.kind === "system")?.content ||
        "",
    ),
    rows,
  ];
}
/** The model returns structured turns; tools are explicit capabilities supplied by the caller. */
export async function load(
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
): Promise<string> {
  if (kind !== "tool") throw new Error(`Unsupported resource kind: ${kind}`);
  if (!context.memory) throw new DependencyUnavailable("memory.read");
  if (!context.model) throw new DependencyUnavailable("model.run");
  const question = typeof body === "string" ? body : JSON.stringify(body),
    [system, rows] = memory(
      await context.memory.read(
        typeof params.selector === "string" ? params.selector : undefined,
      ),
    ),
    messages = model_body(system, question, rows).messages;
  for (let i = 0; i < Number(params.max_turns ?? 8); i++) {
    context.signal?.throwIfAborted();
    const response = await context.model.run({
        messages,
        tools: context.tools?.list() || [],
      }),
      turn = turn_from_payload(response);
    if (!turn)
      return typeof response === "string" ? response : JSON.stringify(response);
    const calls = turn.tool_calls();
    if (!calls.length) return turn.text();
    if (!context.tools) throw new DependencyUnavailable("tools.call");
    messages.push({
      role: "assistant",
      content: turn.text(),
      tool_calls: calls.map((c) => ({
        id: c.id,
        function: { name: c.name, arguments: JSON.stringify(c.arguments) },
      })),
    });
    for (const call of calls) {
      let output: unknown;
      try {
        output = await context.tools.call(
          call.name,
          object(call.arguments),
          context.signal,
        );
      } catch (error) {
        output = {
          error: error instanceof Error ? error.message : String(error),
        };
      }
      messages.push({
        role: "tool",
        tool_call_id: call.id,
        content: typeof output === "string" ? output : JSON.stringify(output),
      });
    }
  }
  throw new Error("Model tool loop exceeded max_turns");
}
