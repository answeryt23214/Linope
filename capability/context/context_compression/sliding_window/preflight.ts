import type { Message, Boundary } from "../../types.js";
export function has_compressible_window(
  messages: Message[],
  options: {
    protect_head_size: (messages: Message[]) => number;
    align_boundary_forward: Boundary;
    find_tail_cut_by_tokens: Boundary;
  },
): boolean {
  const start = options.align_boundary_forward(
    messages,
    options.protect_head_size(messages),
  );
  return start < options.find_tail_cut_by_tokens(messages, start);
}
