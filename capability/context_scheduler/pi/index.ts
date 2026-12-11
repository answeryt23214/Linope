import { openPiSession, parseModelTurn } from "./loop.mjs";
import {
  DependencyUnavailable,
  type JsonObject,
  type CapabilityContext,
} from "../../types.js";
export { openPiSession, parseModelTurn } from "./loop.mjs";
export async function load(
  kind: string,
  body: unknown,
  params: JsonObject = {},
  context: CapabilityContext = {},
) {
  if (kind !== "tool") throw new Error(`Unsupported resource kind: ${kind}`);
  if (!context.model) throw new DependencyUnavailable("model.run");
  const session = await openPiSession({
    cwd: context.cwd,
    agentDir: typeof params.agentDir === "string" ? params.agentDir : undefined,
    askModel: async (messages, tools) =>
      parseModelTurn(await context.model!.run({ messages, tools })),
    onProgress: (text) => context.progress?.({ kind: "progress", text }),
  });
  const abort = () => {
    void session.close();
  };
  context.signal?.addEventListener("abort", abort, { once: true });
  try {
    context.signal?.throwIfAborted();
    return await session.prompt(
      typeof body === "string" ? body : JSON.stringify(body),
    );
  } finally {
    context.signal?.removeEventListener("abort", abort);
    await session.close();
  }
}
