import { KernelService, locations } from "../scripts/kernel-service.mjs";
import { KernelClient } from "../capability/file_system/client.js";
const service = new KernelService({ Client: KernelClient });
export async function connectKernel(_workspace?: string): Promise<boolean> {
  try {
    await service.connect();
    void service.watch();
    return true;
  } catch {
    void service.watch();
    return false;
  }
}
export function kernelConnected(): boolean {
  return !!service.client;
}
export function sendKernel(
  method: string,
  params: unknown = {},
): Promise<unknown> {
  return service.call(method, params);
}
export const subscribeKernel = (listener: (event: any) => void) =>
  service.subscribe(listener);
export const closeKernel = () => service.close();
export const workspace = locations().workspace;
