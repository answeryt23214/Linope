import type { Message, Boundary, Anchor } from "../../types.js";
interface Options {
  token_budget: number;
  protect_last_n: number;
  estimate_message_tokens: (message: Message) => number;
  align_boundary_backward: Boundary;
  align_boundary_forward: Boundary;
  ensure_last_user_message_in_tail: Anchor;
  ensure_last_assistant_message_in_tail: Anchor;
  min_tail_user_messages?: number;
  ensure_last_n_user_messages_in_tail?: (
    messages: Message[],
    cut: number,
    head: number,
    count: number,
  ) => number;
  max_tail_message_floor?: number;
}
export function find_tail_cut_by_tokens(
  messages: Message[],
  head_end: number,
  o: Options,
): number {
  const count = messages.length,
    available = Math.max(0, count - head_end - 1),
    floor = Math.max(
      3,
      Math.min(o.protect_last_n, o.max_tail_message_floor ?? 8),
    ),
    cap = Math.max(3, available - 2),
    minimum = available > 1 ? Math.min(floor, cap, available) : 0,
    ceiling = Math.trunc(o.token_budget * 1.5);
  let accumulated = 0,
    cut = count;
  for (let i = count - 1; i >= head_end; i--) {
    const tokens = o.estimate_message_tokens(messages[i]);
    if (accumulated + tokens > ceiling && count - i >= minimum) break;
    accumulated += tokens;
    cut = i;
  }
  if (cut <= head_end && accumulated <= ceiling && accumulated > 0) {
    let raw = 0;
    for (let i = count - 1; i >= head_end; i--) {
      const tokens = o.estimate_message_tokens(messages[i]);
      if (raw + tokens > o.token_budget && count - i >= minimum) {
        cut = i;
        break;
      }
      raw += tokens;
      cut = i;
    }
  }
  const fallback = count - minimum;
  cut = Math.min(cut, fallback);
  if (cut <= head_end) cut = Math.max(fallback, head_end + 1);
  cut = o.align_boundary_backward(messages, cut);
  cut = o.ensure_last_user_message_in_tail(messages, cut, head_end);
  cut = o.ensure_last_assistant_message_in_tail(messages, cut, head_end);
  if (
    Number.isInteger(o.min_tail_user_messages) &&
    (o.min_tail_user_messages ?? 0) > 1 &&
    o.ensure_last_n_user_messages_in_tail
  )
    cut = o.ensure_last_n_user_messages_in_tail(
      messages,
      cut,
      head_end,
      o.min_tail_user_messages!,
    );
  return o.align_boundary_forward(messages, Math.max(cut, head_end + 1));
}
