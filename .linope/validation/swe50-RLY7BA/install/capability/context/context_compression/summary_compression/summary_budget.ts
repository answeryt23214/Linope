import type { Message } from "../../types.js";
export function compute_summary_budget(
  messages: Message[],
  estimator: (m: Message[]) => number,
  o: { minimum?: number; maximum?: number; ratio?: number } = {},
): number {
  const minimum = o.minimum ?? 2000,
    maximum = o.maximum ?? 10000,
    ratio = o.ratio ?? 0.2;
  if (minimum < 0 || maximum < minimum)
    throw new Error("expected 0 <= minimum <= maximum");
  if (ratio < 0 || ratio > 1) throw new Error("ratio must be between 0 and 1");
  const estimated = estimator(messages);
  if (!Number.isInteger(estimated))
    throw new TypeError("estimator must return an integer");
  return Math.max(
    minimum,
    Math.min(Math.trunc(Math.max(estimated, 0) * ratio), maximum),
  );
}
