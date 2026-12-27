import { load_card } from "../catalog.js";
import {
  callProvider,
  type Interface,
} from "../model_API/model_interface/provider.js";
import {
  DependencyUnavailable,
  object,
  type CapabilityContext,
  type JsonObject,
} from "../../types.js";

const interfaces = new Set([
  "openai_chat",
  "openai_response",
  "anthropic",
  "gemini",
]);
const overrides = [
  "max_tokens",
  "temperature",
  "top_p",
  "thinking_enable",
  "reasoning_effort",
  "parallel_tool_calls",
  "tools",
  "tool_choice",
  "voice",
];
const map = (value: unknown): JsonObject =>
  value && typeof value === "object" && !Array.isArray(value)
    ? (value as JsonObject)
    : {};
const list = (value: unknown): unknown[] =>
  value == null ? [] : Array.isArray(value) ? value : [value];
export function load_interface(card: JsonObject): Interface {
  if (!interfaces.has(String(card.interface)))
    throw new Error(`Unknown model interface: ${card.interface}`);
  return card.interface as Interface;
}
export async function build_payload(
  card: JsonObject,
  options: JsonObject = {},
  context: CapabilityContext = {},
): Promise<JsonObject> {
  const rest = { ...options };
  const parameters = { ...map(card.parameters), ...map(rest.parameters) };
  delete rest.parameters;
  for (const key of overrides)
    if (key in rest) {
      parameters[key] = rest[key];
      delete rest[key];
    }
  let apiKey = rest.api_key;
  delete rest.api_key;
  if (apiKey == null || apiKey === "" || apiKey === "UNSET") {
    if (!context.secrets) throw new DependencyUnavailable("secrets.resolve");
    apiKey = await context.secrets.resolve(String(card.api_key_env || ""));
  }
  if (!apiKey) throw new Error(`Missing credential: ${card.api_key_env}`);
  const payload: JsonObject = {
    ...card,
    ...rest,
    api_key: apiKey,
    parameters,
    messages: [...list(rest.context), ...list(rest.messages ?? card.messages)],
    extra_body: { ...map(card.extra_body), ...map(rest.extra_body) },
    generate_kwargs: {
      ...map(card.generate_kwargs),
      ...map(rest.generate_kwargs),
    },
    client_kwargs: { ...map(card.client_kwargs), ...map(rest.client_kwargs) },
  };
  if (parameters.max_tokens != null && parameters.max_tokens !== "UNSET")
    payload.max_tokens = parameters.max_tokens;
  payload.stream = payload.stream === true;
  if (payload.base_url === "UNSET" || payload.base_url === "")
    payload.base_url = null;
  return payload;
}
export async function call_model(
  card: string | JsonObject = "model.openai_chat_model",
  options: JsonObject = {},
  context: CapabilityContext = {},
) {
  const config =
    typeof card === "string" ? await load_card(card) : object(card);
  return callProvider(
    load_interface(config),
    await build_payload(config, options, context),
    context,
  );
}
export { load_card };
