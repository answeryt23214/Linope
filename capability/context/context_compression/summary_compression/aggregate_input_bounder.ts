export function bound_summary_input(
  content: string,
  o: { max_chars?: number; head_ratio?: number } = {},
): string {
  const maximum = o.max_chars ?? 160000,
    ratio = o.head_ratio ?? 0.45;
  if (maximum < 0) throw new Error("max_chars must be non-negative");
  if (ratio < 0 || ratio > 1)
    throw new Error("head_ratio must be between 0 and 1");
  if (content.length <= maximum) return content;
  const markerFor = (omitted: number) =>
    `\n\n...[summary input truncated: omitted ${omitted.toLocaleString("en-US")} chars from the middle to keep compression prompt bounded]...\n\n`;
  let marker = markerFor(content.length);
  if (marker.length >= maximum) return marker.slice(0, maximum);
  for (let i = 0; i < 2; i++) {
    const remaining = Math.max(maximum - marker.length, 0);
    marker = markerFor(Math.max(content.length - remaining, 0));
    if (marker.length >= maximum) return marker.slice(0, maximum);
  }
  const remaining = Math.max(maximum - marker.length, 0),
    head = Math.trunc(remaining * ratio),
    tail = remaining - head;
  return (
    content.slice(0, head).trimEnd() +
    marker +
    (tail ? content.slice(-tail).trimStart() : "")
  );
}
