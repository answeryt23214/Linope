export function tail_cut(
  messages: unknown[],
  budget: number,
  tokens: unknown[],
): number {
  const count = messages.length;
  if (!count || budget <= 0) return 0;
  let used = 0,
    start = count;
  for (let i = count - 1; i >= 0; i--) {
    const raw = Number(tokens[i] ?? 0),
      weight = Number.isFinite(raw) && raw > 0 ? Math.trunc(raw) : 0;
    if (used + weight > budget) break;
    used += weight;
    start = i;
  }
  return start;
}
