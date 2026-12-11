import { useState } from "react";
import { initialUiState } from "./state";

type Change = { topic: string; value: string };
type ProcessInput = { capability: string; changes?: Change[]; count?: number; cwd?: string; maxRuntimeSeconds?: number; shares?: string[]; with?: Array<{ kind: string; identity: string }>; once?: boolean; ping?: boolean; envFile?: string; envKeys?: string[] };
type CapabilityInput = { capability: string; kind: "tool" | "sandbox"; body: Record<string, unknown>; hold?: boolean; cwd?: string };
const offline = () => "";
const actions = {
  configureMemory: (_input: { backend: "memory" | "local"; path?: string }) => "",
  configureModel: (_input: { cores?: number; capability?: string; changes?: Change[] }) => "",
  createProcess: (_input: ProcessInput) => "",
  loadModelCatalog: offline,
  loadEnvironment: (_input: { path: string; keys?: string[] }) => "",
  saveSecret: (_input: { key: string; value: string }) => "",
  sendToProcess: (_input: { pid: number; text: string; addresses?: string[] }) => "",
};

/** Standalone UI state. Backend-dependent operations are intentionally disabled. */
export function useDesktopState() {
  const [state] = useState(initialUiState);
  return {
    state, actions, canSend: false, connection: state.connection,
    conversations: state.conversations, modelCatalog: state.modelCatalog, turns: state.turns,
    callCapability: (_input: CapabilityInput): Promise<unknown> => Promise.reject(new Error("未连接：能力模块尚未接入界面")),
    newConversation: (_capability: string, _changes?: Change[], _text?: string) => "",
    send: (_text: string) => "",
    sendToConversation: (_conversation: string, _text: string) => "",
    stop: () => {},
  };
}
