# Model runtime

`call_model.ts` loads JSON cards and builds provider payloads. `model_main.ts` accepts text/messages and calls a named card asynchronously. `blocks.ts`, `assembler.ts` and `usage.ts` preserve structured text/reasoning/tool calls, finish state and input/output usage. Progress is an explicit callback.

The four HTTP interfaces are static imports. Credentials come from explicit arguments or `context.secrets`; there is no environment room, CLI pipe or Python SDK dependency. See [capability API](../../README.md).
