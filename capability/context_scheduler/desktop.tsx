import type { CapabilityDesktopProps } from "virtual:capability-desktops";
export const appId = "loop:context_scheduler";
export default function SchedulerDesktop({
  messages = [],
  process,
  onCreateConversation,
  conversations = [],
  onSelectConversation,
  selectedId,
}: CapabilityDesktopProps) {
  return (
    <section className="flex h-full flex-col gap-3 overflow-auto p-4">
      <div className="flex gap-2">
        <strong>上下文查询</strong>
        <button onClick={onCreateConversation}>新建查询</button>
      </div>
      <nav className="flex gap-2">
        {conversations.map((c) => (
          <button
            key={c.id}
            aria-pressed={c.id === selectedId}
            onClick={() => onSelectConversation?.(c.id)}
          >
            {c.pid || "启动中"}
            {c.running ? " · 运行中" : ""}
          </button>
        ))}
      </nav>
      <p>
        {process
          ? "进程 " + process.id + " · " + process.activity
          : "请新建查询或选择已启动的进程"}
      </p>
      {messages.map((m) => (
        <article
          key={m.id}
          className="whitespace-pre-wrap rounded-xl bg-white/40 p-3"
        >
          <small>{m.role === "system" ? "系统" : m.role}</small>
          {m.reasoning ? (
            <details>
              <summary>推理</summary>
              {m.reasoning}
            </details>
          ) : null}
          <p>{m.text}</p>
        </article>
      ))}
    </section>
  );
}
