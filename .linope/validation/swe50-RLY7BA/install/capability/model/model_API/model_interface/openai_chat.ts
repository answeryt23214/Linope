import { callProvider, parts, request } from "./provider.js";
import { assemble } from "../../model_runtime/assembler.js";
import type { CapabilityContext, JsonObject } from "../../../types.js";
export const call_api = (
  payload: JsonObject,
  context: CapabilityContext = {},
) => callProvider("openai_chat", payload, context);
export const build_request = (payload: JsonObject) =>
  request("openai_chat", payload);
export const parse_stream_parts = (value: unknown) =>
  parts("openai_chat", value);
export const parse_response_turn = (value: unknown) =>
  assemble(parts("openai_chat", value)).to_payload();
export const parse_response = (value: unknown) =>
  assemble(parts("openai_chat", value)).text();
