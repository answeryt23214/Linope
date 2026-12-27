import {
  canonical_path,
  writable_roots,
} from "../../sandbox/src/roots_plugin.js";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import os from "node:os";
import {
  SandboxUnavailableError,
  require_confined_mode,
  type ConfinedArgv,
  type RunnerFailureRule,
} from "../../sandbox/src/sandbox_plugin.js";
import {
  bwrap_profile_args,
  landlock_profile_args,
  seatbelt_profile_args,
} from "./profiles_plugin.js";
import type { JsonObject } from "../../../types.js";
export const PLATFORM_CHAINS: Record<string, string[]> = {
  linux: ["bwrap", "landlock"],
  darwin: ["seatbelt"],
  win32: ["windows-acl"],
};
export const STATIC_ENFORCEMENT: Record<string, "full" | "partial"> = {
  bwrap: "full",
  landlock: "full",
  seatbelt: "full",
  "windows-acl": "partial",
};
export const DENIAL_SIGNATURES: Record<string, string[]> = {
  bwrap: ["read-only file system"],
  landlock: ["permission denied"],
  seatbelt: ["operation not permitted"],
  "windows-acl": [
    "access is denied",
    "access to the path",
    "permission denied",
  ],
  runner_command: ["read-only file system", "permission denied"],
};
export const RUNNER_FAILURE_RULES: Record<string, RunnerFailureRule[]> = {
  bwrap: [{ fatal_signatures: ["bwrap: "] }],
  landlock: [
    {
      allowed_exit_codes: [125],
      fatal_signatures: ["landlock-run: "],
      informational_lines: [
        "landlock-run: partial enforcement (older Landlock ABI)",
      ],
    },
  ],
  seatbelt: [{ fatal_signatures: ["sandbox-exec: "] }],
  "windows-acl": [
    { allowed_exit_codes: [127], fatal_signatures: ["windows-acl-run: "] },
  ],
};
export class LocalSandbox {
  private selected: string | undefined;
  constructor(
    readonly options: {
      platform?: string;
      runner_command?: string[];
      runner_failure_signatures?: string[];
      probe_timeout_ms?: number;
      probe?: (runner: string) => boolean;
    } = {},
  ) {
    if (
      Boolean(options.runner_command?.length) !==
      Boolean(options.runner_failure_signatures?.length)
    )
      throw new Error(
        "sandbox-local: runnerCommand and runnerFailureSignatures travel together",
      );
  }
  private probe(runner: string): boolean {
    if (this.options.probe) return this.options.probe(runner);
    const timeout = this.options.probe_timeout_ms ?? 5000,
      argv =
        runner === "bwrap"
          ? [
              "bwrap",
              ...bwrap_profile_args({ mode: "read-only" }),
              "--",
              "true",
            ]
          : runner === "landlock"
            ? ["landlock-run", "--", "true"]
            : runner === "seatbelt"
              ? [
                  "sandbox-exec",
                  "-p",
                  "(version 1) (allow default)",
                  "--",
                  "true",
                ]
              : [
                  process.execPath,
                  fileURLToPath(
                    new URL(
                      "../../sandbox-windows-acl/src/runner_plugin.js",
                      import.meta.url,
                    ),
                  ),
                  "--workspace",
                  os.tmpdir(),
                  "--temp",
                  os.tmpdir(),
                  "--mode",
                  "read-only",
                  "--",
                  "cmd",
                  "/c",
                  "exit",
                  "0",
                ];
    return (
      spawnSync(argv[0], argv.slice(1), {
        timeout,
        windowsHide: true,
        stdio: "ignore",
      }).status === 0
    );
  }
  async confine(argv: string[], policy: JsonObject): Promise<ConfinedArgv> {
    const mode = require_confined_mode(String(policy.mode || ""));
    const roots = await writable_roots(policy);
    policy = { ...policy, writable_roots: roots };
    if (mode === "workspace-write" && !roots.length)
      throw new SandboxUnavailableError(mode, "No approved writable roots");
    if (this.options.runner_command)
      return {
        argv: [
          ...this.options.runner_command,
          ...bwrap_profile_args(policy),
          "--",
          ...argv,
        ],
        enforcement: "full",
        denial_signatures: DENIAL_SIGNATURES.runner_command,
        runner_failure_rules: [
          { fatal_signatures: this.options.runner_failure_signatures! },
        ],
      };
    if (!this.selected) {
      this.selected =
        (PLATFORM_CHAINS[this.options.platform || process.platform] || []).find(
          (r) => this.probe(r),
        ) || "unavailable";
    }
    const runner = this.selected;
    if (runner === "unavailable") throw new SandboxUnavailableError(mode);
    if (runner === "windows-acl" && mode === "workspace-write") {
      const workspace = policy.workspace_root ?? policy.cwd;
      if (
        typeof workspace !== "string" ||
        roots.length !== 1 ||
        roots[0] !== (await canonical_path(workspace))
      ) {
        throw new SandboxUnavailableError(
          mode,
          "Windows ACL requires exactly the approved workspace",
        );
      }
    }
    let prefix: string[];
    if (runner === "bwrap") prefix = ["bwrap", ...bwrap_profile_args(policy)];
    else if (runner === "landlock")
      prefix = ["landlock-run", ...landlock_profile_args(policy)];
    else if (runner === "seatbelt")
      prefix = ["sandbox-exec", ...(await seatbelt_profile_args(policy))];
    else
      prefix = [
        process.execPath,
        fileURLToPath(
          new URL(
            "../../sandbox-windows-acl/src/runner_plugin.js",
            import.meta.url,
          ),
        ),
        "--workspace",
        String(policy.workspace_root || policy.cwd || process.cwd()),
        "--temp",
        os.tmpdir(),
        "--mode",
        mode,
      ];
    return {
      argv: [...prefix, "--", ...argv],
      enforcement: STATIC_ENFORCEMENT[runner],
      denial_signatures: DENIAL_SIGNATURES[runner],
      runner_failure_rules: RUNNER_FAILURE_RULES[runner],
    };
  }
}
export { SandboxUnavailableError };

export const PLUGIN_NAME = "sandbox_local";

export const PLUGIN_VERSION = "1.0";
