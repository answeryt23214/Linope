// Adapted from DeepSeek Harness 0.3.0-rc.4 (MIT). See LICENSE.deepseek.
// Linope supplies normalized, root-relative paths, already sorted by mtime.
export function sampleAcrossTopLevel(
  paths: readonly string[],
  maxItems: number,
) {
  type ActiveGroup = {
    key: string;
    items: string[];
    index: number;
    current: string;
  };
  const groups = new Map<string, string[]>();
  let active: ActiveGroup[] = [];
  for (const path of paths) {
    const key = path.split("/", 1)[0];
    const group = groups.get(key);
    if (group === undefined) {
      const items = [path];
      groups.set(key, items);
      active.push({ key, items, index: 0, current: path });
    } else {
      group.push(path);
    }
  }
  const taken = new Map<string, string[]>();
  let count = 0;
  while (active.length > 0 && count < maxItems) {
    const nextActive: ActiveGroup[] = [];
    for (const { key, items, index, current } of active) {
      if (count >= maxItems) break;
      count += 1;
      const bucket = taken.get(key);
      if (bucket === undefined) taken.set(key, [current]);
      else bucket.push(current);
      const nextIndex = index + 1;
      const nextPath = items[nextIndex];
      if (nextPath !== undefined)
        nextActive.push({ key, items, index: nextIndex, current: nextPath });
    }
    active = nextActive;
  }
  return {
    items: [...taken.values()].flat(),
    shown: taken.size,
    total: groups.size,
  };
}
