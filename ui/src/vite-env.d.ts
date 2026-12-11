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
  export const introductions: Record<string, { summary: string; detail: string }>;
}

interface LinopeDesktopApi {
  desktop: { presented(): void };
  files: { pathFor(file: File): string; open(path: string): Promise<string> };
}
interface Window { linopeDesktop?: LinopeDesktopApi }
