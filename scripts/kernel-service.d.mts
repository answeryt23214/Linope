export function locations(options?: { install?: string; workspace?: string }): {
  install: string;
  workspace: string;
};
export class KernelService {
  constructor(options?: any);
  client: any;
  snapshot: any;
  connect(options?: { start?: boolean }): Promise<any>;
  call(method: string, params?: unknown): Promise<any>;
  subscribe(listener: (event: any) => void): () => void;
  watch(): Promise<void>;
  close(): void;
}
export function kernelBinary(install: string): string;
