import { useEffect, useState } from "react";

interface PolicyView {
  provider?: string | null;
  version?: number;
  sandbox_available?: boolean;
  ceiling?: { resources?: Array<{ kind?: string; operations?: string[] }> };
  installed?: {
    resources?: Array<{ kind?: string; operations?: string[] }>;
  } | null;
}

export function PolicyRanges() {
  const [policy, setPolicy] = useState<PolicyView | null>(null);
  useEffect(() => {
    const kernel = window.linopeDesktop?.kernel;
    if (!kernel) return;
    const refresh = () => {
      void kernel
        .call("policy.show", {})
        .then((value) => setPolicy(value as PolicyView))
        .catch(() => setPolicy(null));
    };
    refresh();
    window.addEventListener("focus", refresh);
    return () => window.removeEventListener("focus", refresh);
  }, []);
  if (!policy) return null;
  const requested = policy.ceiling?.resources ?? [];
  const effective =
    policy.provider && !policy.sandbox_available
      ? []
      : (policy.installed?.resources ?? []);
  return (
    <section className="grid gap-1 text-[13px] text-[#1c1c1e]">
      <div>
        策略提供者 {policy.provider || "未配置"} · 版本 {policy.version ?? 0} ·{" "}
        {policy.provider
          ? policy.sandbox_available
            ? "已连接"
            : "已暂停"
          : "独立运行"}
      </div>
      <div>
        管理员上限：
        {requested
          .map((item) => `${item.kind}(${(item.operations ?? []).join(",")})`)
          .join("；") || "未配置"}
      </div>
      <div>
        策略范围：
        {effective
          .map((item) => `${item.kind}(${(item.operations ?? []).join(",")})`)
          .join("；") || "尚未安装"}
      </div>
    </section>
  );
}
