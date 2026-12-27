import * as m0 from "./deterministic_pipeline.js";
import * as m1 from "./json_args_truncation.js";
import * as m2 from "./media_stripping.js";
import * as m3 from "./old_tool_result_demotion.js";
import * as m4 from "./proactive_prune_gate.js";
import * as m5 from "./protected_tail_pressure.js";
import * as m6 from "./skill_view_guard.js";
import * as m7 from "./tool_pair_sanitizer.js";
import * as m8 from "./tool_result_dedup.js";
import * as m9 from "./tool_result_summary.js";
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
