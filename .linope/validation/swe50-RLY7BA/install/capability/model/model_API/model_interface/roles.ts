const vendor: Record<string, string> = {
  user_msg: "user",
  model_msg: "assistant",
  tool_msg: "tool",
  system_msg: "system",
};
const kernel: Record<string, string> = {
  user: "user_msg",
  assistant: "model_msg",
  model: "model_msg",
  tool: "tool_msg",
  system: "system_msg",
};
export const vendor_role = (role: unknown): string =>
  vendor[String(role ?? "")] ?? String(role ?? "");
export const kernel_role = (role: unknown): string =>
  kernel[String(role ?? "")] ?? String(role ?? "");
