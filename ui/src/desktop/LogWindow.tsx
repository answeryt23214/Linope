import { useEffect, useMemo, useState } from "react";

type DiagnosticResult = {
  requests?: { instances?: Array<{ requests?: Array<Record<string, unknown>> }> };
  events?: Array<Record<string, unknown>>;
  live?: Array<Record<string, unknown>>;
  missing?: string[];
  status?: Record<string, unknown>;
};

export function LogWindow() {
  const api = window.linopeLogs;
  const [request, setRequest] = useState("");
  const [keyword, setKeyword] = useState("");
  const [follow, setFollow] = useState(true);
  const [pending, setPending] = useState(0);
  const [result, setResult] = useState<DiagnosticResult>({});
  const [selected, setSelected] = useState<Record<string, unknown> | null>(null);
  const [detail, setDetail] = useState<unknown>(null);
  const [error, setError] = useState("");

  const rows = useMemo(() => {
    const archived =
      result.requests?.instances?.flatMap((instance) => instance.requests ?? []) ?? [];
    return [...(result.live ?? []), ...archived, ...(result.events ?? [])];
  }, [result]);

  async function refresh() {
    if (!api) {
      setError("日志窗口未连接");
      return;
    }
    try {
      const next = (await api.query({
        view: "diagnostic",
        request_id: request || undefined,
        keyword: keyword || undefined,
        limit: 100,
      })) as DiagnosticResult;
      setResult((prev) => {
        if (!follow && (prev.events?.length ?? 0) > 0) {
          setPending(Math.max(0, (next.events?.length ?? 0) - (prev.events?.length ?? 0)));
          return prev;
        }
        setPending(0);
        return next;
      });
      setError("");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    }
  }

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => {
      if (document.hidden) return;
      void refresh();
    }, 1000);
    return () => window.clearInterval(timer);
  }, [request, keyword, follow]);

  return (
    <main style={{ fontFamily: "sans-serif", padding: 16, color: "#111" }}>
      <header style={{ display: "flex", gap: 8, marginBottom: 12, flexWrap: "wrap" }}>
        <strong>运行日志</strong>
        <input
          placeholder="请求号"
          value={request}
          onChange={(event) => setRequest(event.target.value)}
        />
        <input
          placeholder="关键词"
          value={keyword}
          onChange={(event) => setKeyword(event.target.value)}
        />
        <button type="button" onClick={() => setFollow((value) => !value)}>
          {follow ? "暂停跟随" : "继续跟随"}
        </button>
        {pending > 0 ? <span>新增 {pending} 条</span> : null}
        {result.status ? <span>写入状态已更新</span> : null}
      </header>
      {error ? <p>{error}</p> : null}
      {result.missing?.length ? <p>缺失分卷：{result.missing.join(", ")}</p> : null}
      <section style={{ display: "grid", gridTemplateColumns: "2fr 1fr", gap: 16 }}>
        <ol style={{ margin: 0, paddingLeft: 18 }}>
          {rows.map((row, index) => (
            <li key={index}>
              <button
                type="button"
                onClick={() => {
                  setSelected(row);
                  setDetail(null);
                }}
                style={{ background: "none", border: 0, cursor: "pointer", textAlign: "left" }}
              >
                {String(row.time ?? row.started_at ?? "")} {String(row.event ?? row.request_id ?? "")}{" "}
                {String(row.duration_ms ?? "")} {String(row.business_status ?? row.state ?? "")}
              </button>
            </li>
          ))}
        </ol>
        <aside>
          <h2>详情</h2>
          <pre style={{ whiteSpace: "pre-wrap" }}>{JSON.stringify(selected, null, 2)}</pre>
          {selected?.output_record_id || selected?.input_record_id ? (
            <button
              type="button"
              onClick={async () => {
                if (!api || !selected) return;
                const record_id = selected.output_record_id ?? selected.input_record_id;
                setDetail(await api.detail({ view: "diagnostic", record_id }));
              }}
            >
              查看原文
            </button>
          ) : null}
          {detail ? <pre>{JSON.stringify(detail, null, 2)}</pre> : null}
        </aside>
      </section>
    </main>
  );
}
