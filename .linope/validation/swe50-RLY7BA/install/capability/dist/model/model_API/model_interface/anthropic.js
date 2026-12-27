import { callProvider, parts, request } from "./provider.js";
import { assemble } from "../../model_runtime/assembler.js";
export const call_api = (payload, context = {}) => callProvider("anthropic", payload, context);
export const build_request = (payload) => request("anthropic", payload);
export const parse_stream_parts = (value) => parts("anthropic", value);
export const parse_response_turn = (value) => assemble(parts("anthropic", value)).to_payload();
export const parse_response = (value) => assemble(parts("anthropic", value)).text();
