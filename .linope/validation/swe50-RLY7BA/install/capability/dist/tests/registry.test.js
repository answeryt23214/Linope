import { test } from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { createCapability, } from "../index.js";
import { allDescriptors, descriptor } from "../lp.js";
import quoteReference from "../sandbox/tests/quote-reference.json" with { type: "json" };
import { quoteArg } from "../sandbox/sandbox-windows-acl/src/spawn_plugin.js";
test("LP capability registry retains public names and schemas", () => {
    for (const item of allDescriptors()) {
        const capability = createCapability(item.id);
        assert.equal(capability.name, item.id);
        assert.equal(typeof capability.load, "function");
    }
    assert.equal(createCapability("tools.read").schemas[0].name, "read");
    assert.equal(createCapability("tools.read").schemas[0].parameters.required instanceof
        Array, true);
    assert.equal(createCapability("tools.ask_user").schemas[0].name, "ask_user_question");
    assert.throws(() => createCapability("missing"));
    assert.equal(descriptor("model.gemini_model").id, "model.gemini_model");
    assert.equal(descriptor("context_scheduler").id, "context_scheduler.linope_scheduler");
    assert.equal(descriptor("context.sliding_window").library, true);
    assert(!allDescriptors().some((item) => item.id === "sandbox.sandbox"));
    assert(allDescriptors().some((item) => item.id === "tools.write"));
    for (const [input, expected] of quoteReference)
        assert.equal(quoteArg(input), expected);
});
test("published entry executes file and TS tools with PATH empty and no Python discovery", async () => {
    const folder = await mkdtemp(path.join(os.tmpdir(), "linope-no-python-"));
    try {
        const entry = new URL("../index.js", import.meta.url).href, script = `const {createCapability,SandboxFileAccess,resolve_policy}=await import(${JSON.stringify(entry)});const context={cwd:${JSON.stringify(folder)},files:new SandboxFileAccess(await resolve_policy({scope:'workspace',cwd:${JSON.stringify(folder)}}))};const written=JSON.parse(await createCapability('tools.write',context).load('tool',{file_path:'test.ts',content:'hello'}));if(!written.success)throw new Error(written.error);const code=JSON.parse(await createCapability('tools.run_code').load('tool',{description:'release check',code:'const n: number=24;return n;'}));if(code.result!==24)throw new Error(JSON.stringify(code));console.log('no-python-ok');`;
        const scriptPath = path.join(folder, "release-check.mjs");
        await writeFile(scriptPath, script, "utf8");
        const result = spawnSync(process.execPath, [scriptPath], {
            cwd: folder,
            env: { ...process.env, PATH: "", PYTHONHOME: "", PYTHONPATH: "" },
            encoding: "utf8",
            timeout: 15000,
            windowsHide: true,
        });
        assert.equal(result.status, 0, result.stderr);
        assert.match(result.stdout, /no-python-ok/);
    }
    finally {
        await rm(folder, { recursive: true, force: true });
    }
});
