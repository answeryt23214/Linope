import {
  DependencyUnavailable,
  object,
  failure,
  ok,
  type CapabilityContext,
  type JsonObject,
} from "../../../types.js";
import { schemas } from "../../schema.js";
export const tool_schemas = () => schemas("tools.ask_user");
export async function load(
  kind: string,
  body: unknown,
  _params: JsonObject = {},
  context: CapabilityContext = {},
) {
  if (kind !== "tool") throw new Error(`Unsupported resource kind: ${kind}`);
  try {
    const questions = object(body).questions;
    if (!Array.isArray(questions) || !questions.length)
      throw new Error("questions must be a non-empty list");
    const normalized = questions.map(object);
    if (normalized.some((q) => !q.id || !q.question))
      throw new Error("each question needs id and question");
    if (!context.askUser) throw new DependencyUnavailable("askUser");
    const result = await context.askUser(normalized);
    if (!Array.isArray(result.answers))
      throw new Error("question provider returned no answers");
    return ok({ answers: result.answers });
  } catch (error) {
    return failure(error);
  }
}

export const PLUGIN_NAME = "ask_user";

export const PLUGIN_VERSION = "1.0";
