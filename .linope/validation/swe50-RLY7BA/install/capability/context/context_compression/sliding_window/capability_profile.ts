import * as m0 from "./assistant_anchor.js";
import * as m1 from "./head_protection.js";
import * as m2 from "./last_n_users.js";
import * as m3 from "./preflight.js";
import * as m4 from "./tail_token_cut.js";
import * as m5 from "./tool_group_boundary.js";
import * as m6 from "./turn_pair.js";
import * as m7 from "./user_anchor.js";
import * as m8 from "./user_turns.js";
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
