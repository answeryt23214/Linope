import identity from "../../../../capability/prompt/prompt_card/context_scheduler/identity.md?raw";

type LoadedLoop = {
  id: string;
  name: string;
  capability: string;
  text: string;
  note: string;
};

const loadedLoops: LoadedLoop[] = [
  {
    id: "loop:context_scheduler",
    name: "context_scheduler",
    capability: "context_scheduler.linope_scheduler",
    text: identity.trim(),
    note: "只读查询会附上可见工具的简述。按本次请求展开就绪工具的说明，不调用模型或工具。",
  },
];

function installedLoops(ids: readonly string[]): LoadedLoop[] {
  return loadedLoops.filter((loop) => ids.includes(loop.id));
}

function promptText(
  loop: LoadedLoop,
  overrides: Readonly<Record<string, string>>,
): string {
  return loop.id in overrides ? overrides[loop.id] : loop.text;
}

function loadedPromptText(
  ids: readonly string[],
  overrides: Readonly<Record<string, string>> = {},
): string {
  const chosen = installedLoops(ids);
  const loop = chosen.find((item) => item.id === "loop:context_scheduler");
  return loop ? promptText(loop, overrides) : "";
}

function loopIdForCapability(capability: string): string {
  return (
    loadedLoops.find(
      (loop) =>
        loop.capability === capability || capability === "context_scheduler",
    )?.id ?? ""
  );
}

function promptForProcess(
  capability: string,
  overrides: Readonly<Record<string, string>> = {},
): string | undefined {
  const loop = loadedLoops.find(
    (item) =>
      item.capability === capability || capability === "context_scheduler",
  );
  if (!loop) return undefined;
  if (loop.id in overrides) return overrides[loop.id];
  return undefined;
}

function installedLoopLabel(ids: readonly string[]): string {
  const names = installedLoops(ids).map((loop) => loop.name);
  return names.length > 0 ? names.join("、") : "还没有";
}

export type { LoadedLoop };
export {
  installedLoopLabel,
  installedLoops,
  loadedPromptText,
  loopIdForCapability,
  promptForProcess,
  promptText,
};
