import { callProvider, parts, request } from "./provider.js";
import { assemble } from "../../model_runtime/assembler.js";
export const call_api = (payload, context = {}) => callProvider("openai_chat", payload, context);
export const build_request = (payload) => request("openai_chat", payload);
export const parse_stream_parts = (value) => parts("openai_chat", value);
export const parse_response_turn = (value) => assemble(parts("openai_chat", value)).to_payload();
export const parse_response = (value) => assemble(parts("openai_chat", value)).text();
