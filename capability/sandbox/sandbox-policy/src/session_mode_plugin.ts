import { object, type JsonObject } from "../../../types.js";
import { FILE_MODES as SANDBOX_MODES } from "../../contracts.js";
export const MODE_EVENT = "sandbox/mode";
export function require_sandbox_mode(mode: string): string {
  if (!SANDBOX_MODES.some((m) => m === mode))
    throw new Error(`sandbox/mode carries unknown mode ${mode}`);
  return mode;
}
export function effective_sandbox_mode(events: JsonObject[]): string | null {
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i];
    if (e.type !== MODE_EVENT) continue;
    const mode = object(e.data || {}).mode;
    return mode == null ? null : require_sandbox_mode(String(mode));
  }
  return null;
}
export function set_sandbox_mode(
  session: {
    append?: (type: string, data: JsonObject) => void;
    events?: JsonObject[];
  },
  mode: string,
): void {
  const data = { mode: require_sandbox_mode(mode) };
  if (session.append) session.append(MODE_EVENT, data);
  else if (session.events) session.events.push({ type: MODE_EVENT, data });
  else
    throw new TypeError("session must provide append or a mutable events list");
}
export function validate_mode_event(event: JsonObject): void {
  if (event.type !== MODE_EVENT) return;
  const mode = object(event.data || {}).mode;
  if (mode == null) throw new Error("sandbox/mode carries unknown mode None");
  require_sandbox_mode(String(mode));
}

export const PLUGIN_NAME = "sandbox_session_mode";

export const PLUGIN_VERSION = "1.0";
