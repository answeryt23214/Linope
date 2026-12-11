import type { ProcessDeclaration } from "../types.js";
export function workspace_tool(
  capability: string,
  _changes: unknown,
  mode: string,
): ProcessDeclaration {
  return {
    capability,
    settings: {},
    resources: [
      { kind: "tool", identity: { id: capability }, call_params: {} },
      {
        kind: "sandbox",
        identity: { root: "host" },
        call_params: { mode, scope: "host" },
      },
    ],
  };
}
export function network_tool(capability: string): ProcessDeclaration {
  return {
    capability,
    settings: {},
    resources: [
      { kind: "tool", identity: { id: capability }, call_params: {} },
      { kind: "network", identity: { channel: "ledger" }, call_params: {} },
    ],
  };
}
