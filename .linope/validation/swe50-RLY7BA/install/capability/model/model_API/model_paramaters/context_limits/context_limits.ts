import { context_limit } from "../../../catalog.js";
import type { JsonObject } from "../../../../types.js";
export const MINIMUM_CONTEXT_LENGTH = 64000,
  CONTEXT_PROBE_TIERS = [256000, 128000, 64000, 32000, 16000, 8000];
export const resolve_default_context_length = context_limit;
export const get_next_context_probe_tier = (current: number): number | null =>
  CONTEXT_PROBE_TIERS.find((t) => t < current) ?? null;
const patterns = [
  /max_model_len\s*(?:is\s*)?[:=(]?\s*(\d{4,})/i,
  /maximum model length\s*(?:is\s*)?[:=(]?\s*(\d{4,})/i,
  /(?:max(?:imum)?|limit)\s*(?:context\s*)?(?:length|size|window)?\s*(?:is|of|:)?\s*(\d{4,})/i,
  /context\s*(?:length|size|window)\s*(?:is|of|:)?\s*(\d{4,})/i,
  /(\d{4,})\s*(?:token)?\s*(?:context|limit)/i,
  />\s*(\d{4,})\s*(?:max|limit|token)/i,
  /(\d{4,})\s*(?:max(?:imum)?)\b/i,
];
export function parse_context_limit_from_error(message: string): number | null {
  for (const pattern of patterns) {
    const value = Number(pattern.exec(message)?.[1]);
    if (value >= 1024 && value <= 10000000) return value;
  }
  return null;
}
export function resolve_lower_context_limit_from_error(
  message: string,
  current: number,
): number | null {
  const parsed = parse_context_limit_from_error(message);
  return parsed !== null && parsed < current ? parsed : null;
}
export function is_output_cap_error(message: string): boolean {
  const text = message.toLowerCase();
  return (
    /max_tokens|max_output_tokens|max_completion_tokens/.test(text) &&
    /range of max_tokens should be|available_tokens|available tokens|should be|less than or equal|must be/.test(
      text,
    ) &&
    !/input is too long|prompt is too long|prompt too long|input token|prompt length|prompt contains|reduce the length/.test(
      text,
    )
  );
}
export function parse_available_output_tokens_from_error(
  message: string,
): number | null {
  const text = message.toLowerCase();
  if (!(
    (/max_tokens/.test(text) &&
      /available_tokens|available tokens/.test(text)) ||
    (/in the output/.test(text) && /maximum context length/.test(text)) ||
    (/maximum context length/.test(text) &&
      /requested/.test(text) &&
      /output tokens/.test(text)) ||
    /range of max_tokens should be/.test(text)
  ))
    return null;
  for (const p of [
    /range of max_tokens should be\s*\[\s*\d+\s*,\s*(\d+)\s*\]/,
    /available_tokens[:\s]+(\d+)/,
    /available\s+tokens[:\s]+(\d+)/,
    /=\s*(\d+)\s*$/,
  ]) {
    const value = Number(p.exec(text)?.[1]);
    if (value >= 1) return value;
  }
  const maximum = Number(/maximum context length is (\d+)/.exec(text)?.[1]),
    parts =
      /\((\d+)\s+of text input,\s*(\d+)\s+of tool input,\s*(\d+)\s+in the output\)/.exec(
        text,
      );
  if (maximum && parts) {
    const available = maximum - Number(parts[1]) - Number(parts[2]);
    if (available >= 1) return available;
  }
  const characters = /prompt contains (\d+)\s*character/.exec(text),
    tokens = /prompt contains (?:at least )?(\d+)\s*input tokens/.exec(text),
    input = characters
      ? Math.ceil(Number(characters[1]) / 3)
      : tokens
        ? Number(tokens[1])
        : null;
  return maximum && input !== null && maximum - input >= 1
    ? maximum - input
    : null;
}
export async function recover_missing_context_length(
  _error: unknown,
  request: JsonObject,
) {
  if (!Number.isInteger(request.context_length))
    request.context_length = await context_limit(
      String(request.model || "unknown/model"),
    );
  return null;
}
export function recover_context_probe_tier(
  _error: unknown,
  request: JsonObject,
): JsonObject | null {
  if (!Number.isInteger(request.context_length)) return null;
  const lower = get_next_context_probe_tier(Number(request.context_length));
  return lower ? { ...request, context_length: lower } : null;
}
export function recover_lower_context_from_error(
  error: unknown,
  request: JsonObject,
): JsonObject | null {
  if (!Number.isInteger(request.context_length)) return null;
  const lower = resolve_lower_context_limit_from_error(
    String(error),
    Number(request.context_length),
  );
  return lower ? { ...request, context_length: lower } : null;
}
export function recover_output_token_cap(
  error: unknown,
  request: JsonObject,
): JsonObject | null {
  if (!is_output_cap_error(String(error))) return null;
  const available = parse_available_output_tokens_from_error(String(error));
  return available ? { ...request, max_tokens: available } : null;
}
export async function recover_request(
  error: unknown,
  request: JsonObject,
): Promise<JsonObject | null> {
  await recover_missing_context_length(error, request);
  return (
    recover_lower_context_from_error(error, request) ??
    recover_output_token_cap(error, request) ??
    recover_context_probe_tier(error, request)
  );
}
