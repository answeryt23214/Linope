/// <reference types="vite/client" />

declare module "*.css";

declare module "*?raw" {
  const content: string;
  export default content;
}

declare module "*.jpg" {
  const src: string;
  export default src;
}

declare module "virtual:capability-desktops" {
  import type { ComponentType } from "react";

  export type CapabilityDesktopProps = {
    capability?: string;
    messages?: Array<{
      id: string;
      reasoning?: string;
      role: "assistant" | "error" | "system" | "user";
      stream?: boolean;
      text: string;
    }>;
    process?: {
      activity: "away" | "busy" | "waiting";
      capability: string;
      id: string;
    } | null;
    tasks?: Array<{
      id: string;
      leader: boolean;
      pc: string;
      pid: string;
      registers: Record<string, unknown>;
    }>;
    conversations?: Array<{
      id: string;
      pid: string;
      queued: number;
      running: boolean;
    }>;
    selectedId?: string;
    onSelectConversation?: (id: string) => void;
    onCreateConversation?: () => void;
    cwd?: string;
    lines?: string[];
    call?: (input: {
      capability: string;
      kind: "tool" | "sandbox";
      body: Record<string, unknown>;
      hold?: boolean;
      cwd?: string;
    }) => Promise<unknown>;
  };

  export const desktops: Record<string, ComponentType<CapabilityDesktopProps>>;
  export const loops: Record<string, string>;
  export const introductions: Record<
    string,
    { summary: string; detail: string }
  >;
}

interface KernelEvent {
  kind: string;
  seq?: number;
  pid?: number;
  request_id?: string;
  turn_id?: string;
  instance_id?: string;
  task_id?: string;
  data: Record<string, unknown>;
}
interface LinopeDesktopApi {
  desktop: { presented(): void };
  files: { pathFor(file: File): string; open(path: string): Promise<string> };
  kernel?: {
    connect(): Promise<unknown>;
    call(method: string, params?: unknown): Promise<unknown>;
    openLogs?(): Promise<unknown>;
    subscribe(listener: (event: KernelEvent) => void): () => void;
  };
}
interface LinopeLogsApi {
  query(params?: Record<string, unknown>): Promise<unknown>;
  detail(params?: Record<string, unknown>): Promise<unknown>;
  status(): Promise<unknown>;
}
interface Window {
  linopeDesktop?: LinopeDesktopApi;
  linopeLogs?: LinopeLogsApi;
}
