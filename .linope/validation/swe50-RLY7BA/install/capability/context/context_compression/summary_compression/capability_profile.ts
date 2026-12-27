import * as m0 from "./aggregate_input_bounder.js";
import * as m1 from "./auto_focus.js";
import * as m2 from "./compressed_transcript_assembler.js";
import * as m3 from "./handoff_helpers.js";
import * as m4 from "./latest_task_grounding.js";
import * as m5 from "./real_user_provenance.js";
import * as m6 from "./static_fallback.js";
import * as m7 from "./structured_prompt_builder.js";
import * as m8 from "./summary_budget.js";
import * as m9 from "./summary_runner.js";
import * as m10 from "./summary_text.js";
import * as m11 from "./turn_serializer.js";
import { invoke, type Operations } from "../../index.js";
import type { JsonObject } from "../../../types.js";
export const operations: Operations = {
  ...m0,
  ...m1,
  ...m2,
  ...m3,
  ...m4,
  ...m5,
  ...m6,
  ...m7,
  ...m8,
  ...m9,
  ...m10,
  ...m11,
};
export const load = async (kind: string, body: unknown) =>
  invoke(operations, kind, body);
export const capability_profile = (capability: string) => ({
  capability,
  settings: {},
  resources: [
    { kind: "memory", identity: { scope: capability }, call_params: {} },
  ],
});
