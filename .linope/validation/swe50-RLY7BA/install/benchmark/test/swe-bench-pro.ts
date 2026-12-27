import {
  cpSync,
  existsSync,
  mkdirSync,
  mkdtempDisposableSync,
  mkdtempSync,
  readFileSync,
  readdirSync,
  writeFileSync,
} from "node:fs";
import { basename, join, resolve } from "node:path";
import { tmpdir } from "node:os";
import { execFileSync, spawnSync } from "node:child_process";
import { parseArgs, parseEnv } from "node:util";
import {
  readLp,
  replacePublicDescriptor,
  digest,
} from "../../capability/scripts/lp.mjs";
import { load_card } from "../../capability/model/catalog.ts";
import { declaration_from_card } from "../../capability/model/model_provider/card_profile.ts";
import {
  build_payload,
  load_interface,
} from "../../capability/model/model_runtime/call_model.ts";
import { request } from "../../capability/model/model_API/model_interface/provider.ts";
import {
  extractDiff,
  prepare,
  revision,
  verify,
  type Task,
} from "./swe-verifier.ts";

const started = performance.now();
const elapsed = (start: number) => Math.round(performance.now() - start);
const repoRoot = resolve(import.meta.dirname, "../..");

const ids = [
  "instance_NodeBB__NodeBB-b1f9ad5534bb3a44dab5364f659876a4b7fe34c1-vnan",
  "instance_NodeBB__NodeBB-f9ce92df988db7c1ae55d9ef96d247d27478bc70-vf2cf3cbd463b7ad942381f1c6d077626485a1e9e",
  "instance_ansible__ansible-5c225dc0f5bfa677addeac100a8018df3f3a9db1-v173091e2e36d38c978002990795f66cfc0af30ad",
  "instance_ansible__ansible-77658704217d5f166404fc67997203c25381cb6e-v390e508d27db7a51eece36bb6d9698b63a5b638a",
  "instance_ansible__ansible-935528e22e5283ee3f63a8772830d3d01f55ed8c-vba6da65a0f3baefda7a058ebbd0a8dcafb8512f5",
  "instance_ansible__ansible-949c503f2ef4b2c5d668af0492a5c0db1ab86140-v0f01c69f1e2528b935359cfe578530722bca2c59",
  "instance_ansible__ansible-bec27fb4c0a40c5f8bbcf26a475704227d65ee73-v30a923fb5c164d6cd18280c02422f75e611e8fb2",
  "instance_ansible__ansible-de01db08d00c8d2438e1ba5989c313ba16a145b0-vba6da65a0f3baefda7a058ebbd0a8dcafb8512f5",
  "instance_element-hq__element-web-1077729a19c0ce902e713cf6fab42c91fb7907f1-vnan",
  "instance_element-hq__element-web-27139ca68eb075a4438c18fca184887002a4ffbc-vnan",
  "instance_element-hq__element-web-6205c70462e0ce2e1e77afb3a70b55d0fdfe1b31-vnan",
  "instance_element-hq__element-web-6961c256035bed0b7640a6e5907652c806968478-vnan",
  "instance_flipt-io__flipt-0fd09def402258834b9d6c0eaa6d3b4ab93b4446",
  "instance_flipt-io__flipt-2ce8a0331e8a8f63f2c1b555db8277ffe5aa2e63",
  "instance_flipt-io__flipt-8bd3604dc54b681f1f0f7dd52cbc70b3024184b6",
  "instance_flipt-io__flipt-af7a0be46d15f0b63f16a868d13f3b48a838e7ce",
  "instance_flipt-io__flipt-c6a7b1fd933e763b1675281b30077e161fa115a1",
  "instance_flipt-io__flipt-cd18e54a0371fa222304742c6312e9ac37ea86c1",
  "instance_flipt-io__flipt-f36bd61fb1cee4669de1f00e59da462bfeae8765",
  "instance_future-architect__vuls-2c84be80b65d022c262956cd26fc79d8bb2f7010",
  "instance_future-architect__vuls-878c25bf5a9c9fd88ac32eb843f5636834d5712d",
  "instance_gravitational__teleport-3ff19cf7c41f396ae468797d3aeb61515517edc9-vee9b09fb20c43af7e520f57e9239bbcf46b7113d",
  "instance_gravitational__teleport-769b4b5eec7286b7b14e179f2cc52e6b15d2d9f3-v626ec2a48416b10a88641359a169d99e935ff037",
  "instance_gravitational__teleport-af5e2517de7d18406b614e413aca61c319312171-vee9b09fb20c43af7e520f57e9239bbcf46b7113d",
  "instance_gravitational__teleport-b5d8169fc0a5e43fee2616c905c6d32164654dc6",
  "instance_gravitational__teleport-c1b1c6a1541c478d7777a48fca993cc8206c73b9",
  "instance_internetarchive__openlibrary-00bec1e7c8f3272c469a58e1377df03f955ed478-v13642507b4fc1f8d234172bf8129942da2c2ca26",
  "instance_internetarchive__openlibrary-0d13e6b4bf80bced6c0946b969b9a1b6963f6bce-v76304ecdb3a5954fcf13feb710e8c40fcf24b73c",
  "instance_internetarchive__openlibrary-111347e9583372e8ef91c82e0612ea437ae3a9c9-v2d9a6c849c60ed19fd0858ce9e40b7cc8e097e59",
  "instance_internetarchive__openlibrary-30bc73a1395fba2300087c7f307e54bb5372b60a-v76304ecdb3a5954fcf13feb710e8c40fcf24b73c",
  "instance_internetarchive__openlibrary-3f7db6bbbcc7c418b3db72d157c6aed1d45b2ccf-v430f20c722405e462d9ef44dee7d34c41e76fe7a",
  "instance_internetarchive__openlibrary-630221ab686c64e75a2ce253c893c033e4814b2e-v93c53c13d5f9b383ebb411ee7750b49dcd1a34c6",
  "instance_internetarchive__openlibrary-92db3454aeaa02f89b4cdbc3103f7e95c9759f92-v2c55207218fb8a0138425cbf7d9675272e240b90",
  "instance_internetarchive__openlibrary-b67138b316b1e9c11df8a4a8391fe5cc8e75ff9f-ve8c8d62a2b60610a3c4631f5f23ed866bada9818",
  "instance_internetarchive__openlibrary-f8cc11d9c1575fdba5ac66aee0befca970da8d64-v13642507b4fc1f8d234172bf8129942da2c2ca26",
  "instance_navidrome__navidrome-c90468b895f6171e33e937ff20dc915c995274f0",
  "instance_protonmail__webclients-01b519cd49e6a24d9a05d2eb97f54e420740072e",
  "instance_protonmail__webclients-09fcf0dbdb87fa4f4a27700800ee4a3caed8b413",
  "instance_protonmail__webclients-1501eb765873b2884b6f1944fd242ecfc9d6b103",
  "instance_protonmail__webclients-3f22e2172cbdfd7b9abb2b1d8fd80c16d38b4bbe",
  "instance_protonmail__webclients-51742625834d3bd0d10fe0c7e76b8739a59c6b9f",
  "instance_protonmail__webclients-5d2576632037d655c3b6a28e98cd157f7e9a5ce1",
  "instance_protonmail__webclients-6e1873b06df6529a469599aa1d69d3b18f7d9d37",
  "instance_protonmail__webclients-708ed4a299711f0fa79a907cc5847cfd39c0fc71",
  "instance_protonmail__webclients-8142704f447df6e108d53cab25451c8a94976b92",
  "instance_protonmail__webclients-c5a2089ca2bfe9aa1d85a664b8ad87ef843a1c9c",
  "instance_protonmail__webclients-c8117f446c3d1d7e117adc6e0e46b0ece9b0b90e",
  "instance_qutebrowser__qutebrowser-1a9e74bfaf9a9db2a510dc14572d33ded6040a57-v2ef375ac784985212b1805e1d0431dc8f1b3c171",
  "instance_qutebrowser__qutebrowser-233cb1cc48635130e5602549856a6fa4ab4c087f-v35616345bb8052ea303186706cec663146f0f184",
  "instance_qutebrowser__qutebrowser-ef5ba1a0360b39f9eff027fbdc57f363597c3c3b-v363c8a7e5ccdf6968fc7ab84a2053ac78036691d",
];

type Item = Task & {
  repo: string;
  base_commit: string;
  problem_statement: string;
  requirements: string;
  interface: string;
};

const source = new URL("../SWE-bench_Pro/swe-bench_pro.json", import.meta.url);
const catalog = JSON.parse(readFileSync(source, "utf8")).test as Item[];
const byId = new Map(catalog.map((item) => [item.instance_id, item]));
const items = ids.map((id) => {
  const item = byId.get(id);
  if (!item) throw new Error(`Missing instance ${id}`);
  return item;
});
// tsx benchmark/test/swe-bench-pro.ts --replay .linope/validation/swe-logs 0 1 2 --recount
// --recount adds a separate diagnostic. It never changes the official score.
const { values, positionals: indices } = parseArgs({
  options: {
    replay: { type: "string" },
    recount: { type: "boolean" },
    card: { type: "string" },
    change: { type: "string", multiple: true },
    check: { type: "boolean" },
  },
  allowPositionals: true,
});
const { replay: input, recount } = values;
const replay = input !== undefined;
if (values.check && replay)
  throw new Error("--check cannot be used with --replay");
if (replay && !input.trim()) throw new Error("Expected --replay <directory>");
if (indices.some((i) => !/^\d+$/.test(i) || !items[Number(i)]))
  throw new Error("Invalid argument or question index");
const saved = new Map<
  string,
  { base_commit: string; final: string; file: string; patchSource?: string }
>();
if (input) {
  for (const file of readdirSync(input).filter((f) => f.endsWith(".json"))) {
    const record = JSON.parse(readFileSync(join(input, file), "utf8"));
    if (!ids.includes(record.instance_id) || typeof record.final !== "string")
      continue;
    if (saved.has(record.instance_id))
      throw new Error("Duplicate prediction for " + record.instance_id);
    saved.set(record.instance_id, {
      base_commit: record.base_commit,
      final: record.final,
      file,
      patchSource: record.patchSource,
    });
  }
}
const selected = indices.length
  ? [...new Set(indices.map(Number))]
  : items.flatMap((item, i) =>
      !replay || saved.has(item.instance_id) ? [i] : [],
    );
if (!selected.length) throw new Error("No matching saved predictions");
for (const i of selected) {
  const item = items[i];
  if (!/^[0-9a-f]{40}$/.test(item.base_commit))
    throw new Error("Invalid base commit");
  if (replay && saved.get(item.instance_id)?.base_commit !== item.base_commit)
    throw new Error(
      "Missing prediction or mismatched commit for " + item.instance_id,
    );
}

const problem = (item: Item) =>
  [
    `Repository: ${item.repo}`,
    item.problem_statement,
    item.requirements,
    item.interface,
  ]
    .filter((part) => part.trim())
    .join("\n\n");

const root = resolve(import.meta.dirname, "../../.linope");
const validation = join(root, "validation");
mkdirSync(validation, { recursive: true });
const output = mkdtempSync(join(validation, "swe-score-"));
console.log({ output, revision, replay });
prepare(selected.map((i) => items[i]));

// Use the same LP card, change parser and provider URL builder as model use.
// Nothing from the repository being evaluated can supply an allowlist or key.
async function resolveModel() {
  const card =
    values.card ?? process.env.LINOPE_MODEL_CARD ?? "model.openai_chat_model";
  const changes = values.change ?? [];
  const pairs = changes.map((arg): [string, string] => {
    const split = arg.indexOf("=");
    if (split <= 0) throw new Error("Expected --change topic=value");
    return [arg.slice(0, split), arg.slice(split + 1)];
  });
  const lp = await load_card(card);
  const config = await declaration_from_card(card, lp, pairs);
  const payload = await build_payload(lp, {
    ...config.call_params,
    api_key: "probe",
  });
  const url = new URL(request(load_interface(lp), payload).url);
  if (
    url.protocol !== "https:" ||
    url.username ||
    url.password ||
    !url.hostname
  )
    throw new Error(
      "Expected an HTTPS model endpoint without embedded credentials",
    );
  const secretName = config.api_key_env;
  const file = join(repoRoot, ".env");
  const secret =
    process.env[secretName] ??
    (existsSync(file)
      ? parseEnv(readFileSync(file, "utf8"))[secretName]
      : undefined);
  if (!secret && !values.check)
    throw new Error("Missing model credential: " + secretName);
  return {
    host: url.hostname,
    port: Number(url.port || 443),
    job: {
      model: config.model,
      card,
      changes,
      secretName,
      secret: values.check ? "offline-probe" : secret,
      check: !!values.check,
    },
  };
}

function packagePlugins(stage: string) {
  const policy = JSON.parse(
    readFileSync(join(repoRoot, ".linope/sandbox.json"), "utf8"),
  );
  const target = join(stage, "plugins");
  mkdirSync(target);
  let matched = false;
  for (const name of readdirSync(join(repoRoot, "plugins")).filter((n) =>
    n.endsWith(".lp"),
  )) {
    const source = readFileSync(join(repoRoot, "plugins", name));
    const lp = readLp(source, { loadProgram: true });
    const { descriptor } = lp;
    const files = "program" in lp && lp.program ? Object.keys(lp.program) : [];
    if (
      !files.length ||
      files.some((p) => !p.endsWith(".js")) ||
      descriptor.entry.command[0].program !== "node"
    )
      throw new Error("Expected a portable Node LP: " + name);
    const linux = replacePublicDescriptor(source, { platform: "linux-x64" });
    if (descriptor.id === policy.provider.id) {
      if (digest(source) !== policy.provider.sha256)
        throw new Error("Sandbox policy hash mismatch");
      policy.provider.sha256 = digest(linux);
      matched = true;
    }
    writeFileSync(join(target, name), linux);
  }
  if (!matched) throw new Error("Sandbox policy LP not installed");
  return policy;
}

const dockerfile = `FROM rust:1.94-slim-bookworm AS kernel
WORKDIR /src
COPY kernel/ ./
RUN cargo build --locked --release --bin linope-kernel

FROM node:24-bookworm AS runtime
WORKDIR /opt/linope
COPY capability/package*.json ./capability/
RUN cd capability && npm ci --omit=dev --ignore-scripts --no-audit --no-fund && mv node_modules ..
COPY --from=kernel /src/target/release/linope-kernel ./dist/
COPY plugins/ ./plugins/
COPY scripts/kernel-service.mjs ./scripts/
COPY capability/dist/ ./capability/dist/
COPY package.json ./
RUN cp /usr/local/bin/node dist/node && tar -czf /runtime.tar.gz -C /opt linope
FROM scratch
COPY --from=runtime /runtime.tar.gz /
`;

function buildRuntime(destination: string) {
  const tmp = mkdtempDisposableSync(join(tmpdir(), "linope-build-"));
  try {
    for (const path of [
      "kernel",
      "package.json",
      "scripts/kernel-service.mjs",
      "capability/package.json",
      "capability/package-lock.json",
      "capability/dist",
    ]) {
      cpSync(join(repoRoot, path), join(tmp.path, path), {
        recursive: true,
        filter: (file) =>
          !["target", "node_modules", ".env", ".git", ".linope"].includes(
            basename(file),
          ),
      });
    }
    const policy = packagePlugins(tmp.path);
    writeFileSync(join(tmp.path, "Dockerfile"), dockerfile);
    execFileSync(
      "docker",
      [
        "build",
        "--platform",
        "linux/amd64",
        "--output",
        "type=local,dest=" + destination,
        tmp.path,
      ],
      { stdio: "inherit" },
    );
    return policy;
  } finally {
    tmp.remove();
  }
}

const relay = String.raw`const net = require("node:net");
const [host, port] = process.argv.slice(1);
net.createServer(client => {
  const upstream = net.connect(Number(port), host);
  upstream.on("error", () => client.destroy());
  client.on("error", () => upstream.destroy());
  client.pipe(upstream).pipe(client);
}).listen("/channel/api");`;

const runner = String.raw`import fs from "node:fs";
import net from "node:net";
import tls from "node:tls";
import { once } from "node:events";
import { randomUUID } from "node:crypto";
import { KernelService } from "./scripts/kernel-service.mjs";
import { turn_from_payload } from "./capability/dist/model/model_runtime/blocks.js";

const job = JSON.parse(fs.readFileSync(0, "utf8"));
const { host, port, native, cwd, model, card, changes, secret, secretName } = job;
let bridge;
if (!native) {
  if (fs.readdirSync("/sys/class/net").some(n => n !== "lo"))
    throw Error("Task container has an external network interface");
  bridge = net.createServer(client => {
    const socket = net.connect("/channel/api");
    client.on("error", () => socket.destroy());
    socket.on("error", () => client.destroy());
    client.pipe(socket).pipe(client);
  });
  bridge.listen(port, "127.0.0.1");
  await once(bridge, "listening");
  bridge.unref();
}
const probe = tls.connect({ host, port, servername: host, timeout: 20000 });
probe.on("timeout", () => probe.destroy(Error("Model TLS timeout")));
await once(probe, "secureConnect");
probe.destroy();
const other = net.connect({host:"192.0.2.1",port,timeout:1500});
other.on("timeout", () => other.destroy(Error("blocked")));
const blocked = await once(other, "connect").then(() => false, () => true);
other.destroy();
if (!blocked) throw Error("Unexpected outbound connection");

const service = new KernelService({install:"/opt/linope", workspace:cwd});
fs.mkdirSync(".linope",{recursive:true});
fs.writeFileSync(".linope/sandbox.json",JSON.stringify(job.policy));
try {
  try { await service.connect(); }
  catch (error) {
    const logs = fs.readFileSync(".linope/kernel-service.log","utf8");
    throw Error(String(error)+"\n"+logs.slice(-1000));
  }
  const command = (argv, ms=60_000) => service.client.call(
    "command.execute", {argv,request_id:randomUUID()}, ms);
  if (secret) await service.call("secrets.set",{name:secretName,value:secret});
  await command(["model","use",card,...changes.flatMap(c => ["--change",c])]);
  const active = (await service.call("kernel.snapshot")).model;
  if (!active.configured || active.model !== model || active.capability !== card)
    throw Error("Active model differs from the allowed model");
  const {processes:[{pid}]} = await command(["process","start","context_scheduler.linope_scheduler"]);
  const result = {model,card,host,port,network:native?"harbor-allowlist":"none+socket",tls:true,blocked,pid};
  if (!job.check) {
    const start = performance.now();
    try {
      const answer = await command(["load","tool",String(pid),"with","model","--",job.problem],job.budget*1000);
      result.final = typeof answer === "string" ? answer : turn_from_payload(answer)?.text() ?? "";
    } catch (e) {
      result.error = String(e).replaceAll(secret,"[redacted]").slice(0,500);
    } finally {
      result.solveMs = Math.round(performance.now()-start);
    }
  }
  process.stdout.write(JSON.stringify(result));
} finally {
  await service.client?.call("kernel.stop",{},10000).catch(()=>{});
  service.close();
  bridge?.close();
}
`;

// Harbor's supported SDK is Python. Keep its adapter local to this benchmark.
const harbor = String.raw`import asyncio, json, sys, tempfile, tomllib, uuid
from pathlib import Path
from harbor.environments.docker.docker import DockerEnvironment
from harbor.models.task.config import EnvironmentConfig, NetworkPolicy
from harbor.models.trial.paths import TrialPaths

cfg = json.load(sys.stdin)
task = Path(cfg["task"])
spec = tomllib.loads((task / "task.toml").read_text("utf-8"))
image = EnvironmentConfig.model_validate(spec["environment"])
if image.docker_image != cfg["image"] or spec["agent"]["network_mode"] != "no-network":
    raise RuntimeError("Unexpected task image or agent network policy")
paths = TrialPaths(Path(cfg["output"]))
paths.mkdir()
host, port = cfg["host"], cfg["port"]
policy = NetworkPolicy(network_mode="allowlist", allowed_hosts=[host])
budget = int(spec["agent"]["timeout_sec"])

async def run(tmp):
    # Docker Desktop kernels without nft_fib_inet cannot run Harbor's nftables sidecar.
    # In that case the task has loopback only, with a single fixed TCP destination.
    overlays = []
    native = DockerEnvironment._egress_control_kernel_support()
    if not native:
        overlay = tmp / "compose.json"
        overlay.write_text(json.dumps({
            "services": {
                "main": {"network_mode": "none", "extra_hosts": {host: "127.0.0.1"},
                         "cap_drop": ["NET_RAW"], "volumes": ["channel:/channel:ro"],
                         "depends_on": {"endpoint": {"condition": "service_healthy"}}},
                "endpoint": {
                    "image": "node:24-bookworm", "volumes": ["channel:/channel"],
                    "command": ["node", "-e", cfg["pipe"], host, str(port)],
                    "healthcheck": {"test": ["CMD", "test", "-S", "/channel/api"],
                                    "interval": "1s", "retries": 15}
                }
            }, "volumes": {"channel": {}}
        }), encoding="utf-8")
        overlays.append(overlay)
    env = DockerEnvironment(
        environment_dir=tmp, environment_name=task.name, session_id="swe-"+uuid.uuid4().hex[:14],
        trial_paths=paths, task_env_config=image, enable_environment_dir_upload=False,
        network_policy=policy if native else None, extra_docker_compose=overlays)
    if native and not env.capabilities.network_allowlist:
        raise RuntimeError("Harbor cannot enforce the requested allowlist")
    async def checked(command):
        r = await env.exec(command=command, user="root", timeout_sec=180)
        if r.return_code:
            raise RuntimeError((r.stderr or r.stdout or "sandbox command failed")[-1600:])
        return (r.stdout or "").strip()

    try:
        await env.start(force_build=False)
        cwd = await checked("cd /app 2>/dev/null || cd /testbed || exit 1; git rev-parse --show-toplevel")
        if cwd not in ("/app", "/testbed") or await checked("cd "+cwd+" && git rev-parse HEAD") != cfg["base"]:
            raise RuntimeError("Unexpected sandbox base commit")
        print("Harbor Docker:", cwd, "network:", "allowlist" if native else "none + socket", host, port, flush=True)
        await env.upload_file(cfg["bundle"], "/tmp/runtime.tar.gz")
        await checked("mkdir -p /opt && tar -xzf /tmp/runtime.tar.gz -C /opt")
        await env.upload_file(cfg["runner"], "/opt/linope/run.mjs")
        git = "cd "+cwd+" && export GIT_INDEX_FILE=/tmp/swe.index && "
        stage = "git add -A -- . ':(top,exclude).linope' && "
        base = await checked(git+"git read-tree HEAD && "+stage+"git write-tree")
        cfg["job"].update({"cwd":cwd, "native":native, "budget":budget, "host":host, "port":port})
        # stdin keeps the credential out of container metadata, Compose files and argv.
        try:
            r = await env._run_docker_compose_command(
                ["exec", "-T", "-u", "root", "-w", cwd, "main", "env",
                 "PATH=/opt/linope/dist:/usr/local/bin:/usr/bin:/bin",
                 "/opt/linope/dist/node", "/opt/linope/run.mjs"],
                stdin_data=json.dumps(cfg["job"]).encode(), check=False, timeout_sec=budget+100)
            if r.return_code:
                raise RuntimeError((r.stderr or r.stdout or "Linope failed")[-1600:])
            result = json.loads(r.stdout)
            (paths.trial_dir / "answer.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        finally:
            await checked(git+stage+"git diff --cached --binary --no-ext-diff "+base+" > /tmp/model.patch")
            await env.download_file("/tmp/model.patch", paths.trial_dir / "model.patch")
    finally:
        await env.stop(delete=True)

with tempfile.TemporaryDirectory(prefix="swe-harbor-") as d:
    asyncio.run(run(Path(d)))
`;

const write = (file: string, data: unknown) =>
  writeFileSync(join(output, file), JSON.stringify(data, null, 2) + "\n");

type Answer = {
  final?: string;
  solveMs?: number;
  error?: string;
  network?: string;
  model?: string;
  host?: string;
};
const scratch = replay
  ? undefined
  : mkdtempDisposableSync(join(tmpdir(), "swe-runtime-"));
const results = [];
try {
  const model = replay ? undefined : await resolveModel();
  const policy = scratch ? buildRuntime(scratch.path) : undefined;
  if (scratch) writeFileSync(join(scratch.path, "run.mjs"), runner);
  for (const index of selected) {
    const start = performance.now();
    const item = items[index];
    const { instance_id, base_commit, repo, docker_image } = item;
    const info = { index, instance_id, base_commit, repo, docker_image };
    const key = String(index + 1).padStart(2, "0");
    const dir = join(output, key);
    mkdirSync(dir);
    console.log({ index, instance_id });
    let answer: Answer = {};
    let verifyMs: number | null = null;
    let patchSource = "workspace";
    try {
      const prior = saved.get(instance_id);
      const patch = join(dir, "model.patch");
      if (prior && input) {
        answer.final = prior.final;
        patchSource = prior.patchSource ?? "legacy-answer";
        if (prior.patchSource) cpSync(join(input, key, "model.patch"), patch);
        else writeFileSync(patch, extractDiff(prior.final));
      } else if (scratch && model) {
        if (docker_image !== "ghcr.io/scaleapi/swe-bench_pro-v2:" + instance_id)
          throw new Error("Unexpected image");
        const config = {
          task: join(root, "swe-eval/v2/tasks", instance_id),
          image: docker_image,
          base: base_commit,
          output: dir,
          bundle: join(scratch.path, "runtime.tar.gz"),
          runner: join(scratch.path, "run.mjs"),
          pipe: relay,
          ...model,
          job: { ...model.job, policy, problem: problem(item) },
        };
        const python = process.env.HARBOR_PYTHON;
        const args = python
          ? []
          : [
              "run",
              "--no-project",
              "--python",
              "3.12",
              "--with",
              "harbor==0.31.0",
              "python",
            ];
        const run = spawnSync(
          python ?? "uv",
          [...args, "-I", "-X", "utf8", "-c", harbor],
          {
            input: JSON.stringify(config),
            encoding: "utf8",
            stdio: ["pipe", "inherit", "inherit"],
            windowsHide: true,
          },
        );
        if (run.error) throw run.error;
        if (existsSync(join(dir, "answer.json")))
          answer = JSON.parse(readFileSync(join(dir, "answer.json"), "utf8"));
        if (run.status !== 0)
          throw new Error("Harbor failed with exit code " + run.status);
        if (values.check) {
          console.log(answer);
          if (!answer.network) throw new Error("Missing sandbox probe");
          continue;
        }
      } else throw new Error("Missing capture");
      const { final, ...metadata } = answer;
      const capture = {
        ...info,
        ...metadata,
        patchSource,
        patchBytes: readFileSync(patch).length,
      };
      write(key + ".json", { ...capture, final, source: prior?.file });
      console.log({
        solveMs: answer.solveMs,
        patchSource,
        patchBytes: capture.patchBytes,
      });
      const verifyStart = performance.now();
      let official;
      try {
        official = verify(item, dir);
      } finally {
        verifyMs = elapsed(verifyStart);
      }
      let diagnostic;
      if (recount && !official.applies) {
        try {
          diagnostic = verify(item, dir, true);
        } catch (error) {
          diagnostic = { error: String(error) };
        }
      }
      results.push({
        ...capture,
        official,
        diagnostic,
        correct: answer.error ? null : official.reward === 1,
        verifyMs,
        elapsedMs: elapsed(start),
      });
    } catch (error) {
      results.push({
        ...info,
        correct: null,
        solveMs: answer.solveMs,
        verifyMs,
        error: String(error),
        elapsedMs: elapsed(start),
      });
    }
    console.dir(results.at(-1), { depth: 5, maxArrayLength: 5 });
    write("results.json", results);
  }
} finally {
  scratch?.remove();
}
const total = selected.length;
const passed = results.filter((r) => r.correct === true).length;
const failed = results.filter((r) => r.correct === false).length;
const errors = results.length - passed - failed;
const summary = {
  total,
  passed,
  failed,
  errors,
  accuracy: errors || values.check ? null : passed / total,
  solveMs:
    replay || values.check
      ? null
      : results.reduce((sum, r) => sum + (r.solveMs ?? 0), 0),
  totalMs: elapsed(started),
};
write("summary.json", {
  revision,
  replay,
  check: !!values.check,
  ...summary,
  results,
});
console.log({ ...summary, output });
if (errors || failed) process.exitCode = errors ? 2 : 1;
