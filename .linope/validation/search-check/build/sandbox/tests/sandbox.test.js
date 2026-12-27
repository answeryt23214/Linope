import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, mkdir, rm, realpath } from "node:fs/promises";
import path from "node:path";
import os from "node:os";
import { resolve_policy, resolve_path } from "../access.js";
import { LocalSandbox } from "../sandbox-local/src/sandbox_local_plugin.js";
import { bwrap_profile_args, landlock_profile_args, seatbelt_profile_args, } from "../sandbox-local/src/profiles_plugin.js";
import { SandboxUnavailableError, requires_confine, require_confined_mode, SANDBOX_MODES, } from "../sandbox/src/sandbox_plugin.js";
import { writable_roots, canonical_path } from "../sandbox/src/roots_plugin.js";
import { approve_escalation, validate_escalation_args, sandbox_denial_marker, } from "../sandbox/src/escalation_plugin.js";
import { SandboxPolicy, render_policy_context, } from "../sandbox-policy/src/sandbox_policy_plugin.js";
import { effective_sandbox_mode, set_sandbox_mode, validate_mode_event, } from "../sandbox-policy/src/session_mode_plugin.js";
import { workspaceWriteSid, tempWriteSid, } from "../sandbox-windows-acl/src/workspace_sid_plugin.js";
import { quoteArg, buildCommandLine, } from "../sandbox-windows-acl/src/spawn_plugin.js";
import { Win32Error } from "../sandbox-windows-acl/src/errors_plugin.js";
import { assertPrivateTempDisjoint, assertTempRootOutsideWorkspace, } from "../sandbox-windows-acl/src/path_boundary_plugin.js";
const quoteCases = [
    ["", '""'],
    ["a", "a"],
    ["a b", '"a b"'],
    ['a"b', '"a\\"b"'],
    ["a\\b", "a\\b"],
    ["a b\\", '"a b\\\\"'],
];
for (const [raw, quoted] of quoteCases)
    test(`Windows command quoting ${JSON.stringify(raw)}`, () => assert.equal(quoteArg(raw), quoted));
test("Windows SID identities are stable, distinct, byte-sensitive and domain-separated", () => {
    assert.equal(workspaceWriteSid("A"), workspaceWriteSid("A"));
    assert.notEqual(workspaceWriteSid("A"), workspaceWriteSid("a"));
    assert.notEqual(workspaceWriteSid("A"), workspaceWriteSid("B"));
    assert.notEqual(workspaceWriteSid("A"), tempWriteSid("A"));
    assert.match(tempWriteSid("A"), /^S-1-4-\d+-\d+-1$/);
    assert.match(buildCommandLine("prog.exe", ["a b"]), /^prog.exe/);
    const e = new Win32Error("CreateRestrictedToken", 5, "denied");
    assert.equal(e.win32Code, 5);
    assert.match(e.message, /CreateRestrictedToken.*5.*denied/);
});
test("canonical roots and private temp boundaries preserve path identity", async () => {
    const root = await mkdtemp(path.join(os.tmpdir(), "linope-roots-"));
    try {
        const nested = path.join(root, "nested");
        await mkdir(nested);
        assert.throws(() => assertTempRootOutsideWorkspace(root, nested));
        assert.doesNotThrow(() => assertTempRootOutsideWorkspace(nested, root));
        assert.throws(() => assertPrivateTempDisjoint([root], nested));
        assert.equal(await canonical_path(root), await realpath(root));
        assert.equal(await canonical_path(root + "/missing"), path.join(await realpath(root), "missing"));
        assert.deepEqual(await writable_roots({ mode: "read-only" }), []);
        assert.deepEqual(await writable_roots({ mode: "danger-full-access" }), []);
        assert.deepEqual(await writable_roots({
            mode: "workspace-write",
            writable_roots: [root, root],
        }), [await realpath(root)]);
    }
    finally {
        await rm(root, { recursive: true, force: true });
    }
});
test("host scope preserves cwd as a hint and workspace scope enforces roots and secrets", async () => {
    const root = await mkdtemp(path.join(os.tmpdir(), "linope-policy-"));
    try {
        const host = await resolve_policy({ cwd: root, scope: "host" });
        assert(host.roots.includes(path.parse(root).root));
        await assert.rejects(resolve_path(path.join(root, ".env"), host), /blocked/);
        const narrow = await resolve_policy({ scope: "workspace", cwd: root });
        await assert.rejects(resolve_path(path.join(root, "..", "outside"), narrow), /outside/);
        await assert.rejects(resolve_policy({ mode: "unknown", cwd: root }));
    }
    finally {
        await rm(root, { recursive: true, force: true });
    }
});
test("sandbox vocabulary and unavailable errors fail closed", async () => {
    assert.deepEqual(SANDBOX_MODES, [
        "read-only",
        "workspace-write",
        "danger-full-access",
    ]);
    assert.equal(requires_confine("danger-full-access"), false);
    assert.throws(() => require_confined_mode("danger-full-access"));
    const e = new SandboxUnavailableError("read-only", "probe");
    assert.equal(e.code, "SANDBOX_UNAVAILABLE");
    assert.match(e.message, /probe/);
    await assert.rejects(new LocalSandbox({ platform: "linux", probe: () => false }).confine(["anything"], { mode: "read-only" }), /refusing to run/);
});
test("platform profiles, explicit runner contract and host execution", async () => {
    const policy = {
        mode: "workspace-write",
        scope: "workspace",
        workspace_root: "/project",
        writable_roots: ["/project"],
    };
    assert(bwrap_profile_args(policy).includes("--tmpfs"));
    assert(landlock_profile_args(policy).includes("/project"));
    assert((await seatbelt_profile_args(policy))
        .join(" ")
        .includes(JSON.stringify(await canonical_path("/project"))));
    assert.throws(() => new LocalSandbox({ runner_command: ["runner"] }));
    const wrapped = await new LocalSandbox({
        runner_command: ["runner"],
        runner_failure_signatures: ["runner failed"],
    }).confine(["echo", "ok"], policy);
    assert.equal(wrapped.argv[0], "runner");
    await assert.rejects(new LocalSandbox().confine(["echo"], {
        mode: "workspace-write",
        scope: "host",
    }), SandboxUnavailableError);
    assert.deepEqual(await writable_roots({ ...policy, writable_roots: [] }), []);
    assert(!landlock_profile_args({ ...policy, writable_roots: [] }).includes("/project"));
});
test("policy precedence is per-call approval then session event then deployment default", async () => {
    const cwd = process.cwd(), session = {
        id: "s",
        header: { cwd },
        events: [],
    };
    const policy = new SandboxPolicy({ workspace_root: cwd });
    assert.equal((await policy.resolve()).mode, "read-only");
    assert.equal((await policy.resolve({ mode: "danger-full-access" })).mode, "read-only");
    set_sandbox_mode(session, "workspace-write");
    assert.equal(session.events.length, 1);
    assert.equal(effective_sandbox_mode(session.events), "workspace-write");
    assert.equal((await policy.resolve({ session })).mode, "workspace-write");
    assert.equal((await policy.resolve({ session, mode: "read-only" })).mode, "read-only");
    assert.equal(await policy.render(), "");
    for (const mode of SANDBOX_MODES)
        assert.match(render_policy_context({ mode, workspace_root: cwd }), new RegExp(mode));
    assert.throws(() => validate_mode_event({ type: "sandbox/mode", data: { mode: "forged" } }));
});
test("escalation asks only for a wider mode, and all unavailable/denial outcomes fail", async () => {
    assert.throws(() => validate_escalation_args("workspace-write"));
    assert.throws(() => validate_escalation_args(null, "why"));
    assert.throws(() => validate_escalation_args("workspace-write", " "));
    assert.match(sandbox_denial_marker("read-only"), /read-only/);
    let asked = 0;
    const request = {
        requested_mode: "workspace-write",
        effective_mode: "read-only",
        justification: "write fixture",
    };
    const mode = await approve_escalation(request, {
        agent: { id: "local" },
        approver: (payload) => {
            asked++;
            assert.match(String(payload.reason), /write fixture/);
            return "allowed-once";
        },
    });
    assert.equal(mode, "workspace-write");
    await assert.rejects(approve_escalation({ ...request, requested_mode: "read-only" }, {
        agent: {},
        approver: () => {
            asked++;
            return "allowed-once";
        },
    }));
    assert.equal(asked, 1);
    await assert.rejects(approve_escalation(request, {}));
    for (const outcome of ["rejected", "cancelled", "unavailable"])
        await assert.rejects(approve_escalation(request, { agent: {}, approver: () => outcome }));
});
