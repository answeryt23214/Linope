# openai_response_model

`openai_response_model.json` owns model defaults. `openai_response_model_plugin.ts` exposes async `load(kind, body, callParams, context)` and `capability_profile`. Cards and capacity rules come from `model/catalog.json`; caller changes are validated against declared parameters. The static module is registered as `model.openai_response_model` in `capability/index.ts`.

No kernel process is launched. Supply credentials explicitly through the capability context. Network tests use local replacements. See [capability API](../../../README.md).
