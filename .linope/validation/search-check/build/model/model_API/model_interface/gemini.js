import { callProvider, parts, request } from "./provider.js";
import { assemble } from "../../model_runtime/assembler.js";
export const call_api = (payload, context = {}) => callProvider("gemini", payload, context);
export const build_request = (payload) => request("gemini", payload);
export const parse_stream_parts = (value) => parts("gemini", value);
export const parse_response_turn = (value) => assemble(parts("gemini", value)).to_payload();
export const parse_response = (value) => assemble(parts("gemini", value)).text();
