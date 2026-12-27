import { AppFrame } from "@/desktop/apps/shell";
import { PolicyRanges } from "@/desktop/setting/PolicyRanges";

export const appId = "sandbox:沙盒工具";

export default function SandboxDesktop() {
  return (
    <AppFrame>
      <PolicyRanges />
    </AppFrame>
  );
}
