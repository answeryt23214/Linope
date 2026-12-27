import { execFileSync, spawnSync } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";

export const revision = "66f92766bba642462d4bbe5479e83f91f9211862";
const cache = resolve(import.meta.dirname, "../../.linope/swe-eval");
const upstream = "https://github.com/scaleapi/SWE-bench_Pro-os.git";
const files = [
  "test.sh",
  "run_script.sh",
  "parser.py",
  "config.json",
  "test_patch.patch",
];

export type Task = {
  instance_id: string;
  docker_image: string;
  fail_to_pass: string;
  pass_to_pass: string;
};

// Fetch only the selected V2 verifiers. Never run scripts from a model workspace.
export function prepare(tasks: Task[]) {
  const git = (...args: string[]) =>
    execFileSync("git", ["-C", cache, "-c", "core.autocrlf=false", ...args], {
      encoding: "utf8",
      maxBuffer: 8 * 1024 * 1024,
    });
  if (!existsSync(join(cache, ".git"))) {
    mkdirSync(cache, { recursive: true });
    git("init");
    git("remote", "add", "origin", upstream);
    git("config", "remote.origin.promisor", "true");
    git("config", "remote.origin.partialclonefilter", "blob:none");
    git("fetch", "--depth=1", "--filter=blob:none", "origin", revision);
    git("sparse-checkout", "init", "--cone");
    git("checkout", "--detach", revision);
  }
  if (git("rev-parse", "HEAD").trim() !== revision)
    throw new Error("Unexpected SWE-bench Pro verifier version in " + cache);
  const paths = tasks.map((t) => "v2/tasks/" + t.instance_id + "/tests");
  const missing = paths.filter((p) => !existsSync(join(cache, p, "test.sh")));
  if (missing.length) git("sparse-checkout", "add", ...missing);
  const sums = new Map(
    git("show", "HEAD:v2/SHA256SUMS")
      .trim()
      .split("\n")
      .map((line) => [line.slice(66), line.slice(0, 64)] as const),
  );
  for (const path of paths) {
    for (const file of files) {
      const hash = createHash("sha256")
        .update(readFileSync(join(cache, path, file)))
        .digest("hex");
      if (hash !== sums.get(path.slice(3) + "/" + file))
        throw new Error("Verifier checksum mismatch: " + path + "/" + file);
    }
  }
  execFileSync("docker", ["version", "--format", "{{.Server.Version}}"]);
}

export function extractDiff(answer: string) {
  const text = answer.replaceAll("\r\n", "\n");
  const fenced = text.match(
    /^[ \t]*```(?:diff|patch)?[ \t]*\n([\s\S]*?)^```[ \t]*$/im,
  );
  const patch = fenced?.[1] ?? text;
  return patch && !patch.endsWith("\n") ? patch + "\n" : patch;
}

function count(required: string, passed: Set<string>) {
  const names = new Set<string>(JSON.parse(required));
  const missing = [...names].filter((name) => !passed.has(name));
  return { total: names.size, passed: names.size - missing.length, missing };
}

// Match v2/tooling/patch_replay.py. Even a failed patch command may leave
// partial edits. The official test.sh reward decides the score in all cases.
const replay = `git apply --verbose /tmp/replay.patch ||
git apply --3way /tmp/replay.patch ||
patch --fuzz=3 -p1 -i /tmp/replay.patch`;

export function verify(task: Task, dir: string, recount = false) {
  const logs = join(dir, recount ? "recount" : "official");
  mkdirSync(logs);
  const tests = join(cache, "v2/tasks", task.instance_id, "tests");
  const name = "swe-" + randomUUID();
  if (
    task.docker_image !==
    "ghcr.io/scaleapi/swe-bench_pro-v2:" + task.instance_id
  )
    throw new Error("Unexpected image for " + task.instance_id);
  const script = `set -e
cd /app 2>/dev/null || cd /testbed
cp /input.patch /tmp/replay.patch
rc=0
if [ -s /tmp/replay.patch ]; then
  {
    ${recount ? "git apply --verbose --recount /tmp/replay.patch" : replay}
  } </dev/null > /logs/verifier/apply.log 2>&1 || rc=$?
else
  rc=1
fi
echo "$rc" > /logs/verifier/apply.rc
git diff HEAD --stat > /logs/verifier/changes.txt
bash /tests/test.sh`;
  const run = spawnSync(
    "docker",
    [
      "run",
      "--rm",
      "--name",
      name,
      "--platform",
      "linux/amd64",
      "--network",
      "bridge",
      "--mount",
      "type=bind,src=" + tests + ",dst=/tests,readonly",
      "--mount",
      "type=bind,src=" +
        join(dir, "model.patch") +
        ",dst=/input.patch,readonly",
      "--mount",
      "type=bind,src=" + logs + ",dst=/logs/verifier",
      "--entrypoint",
      "/bin/bash",
      task.docker_image,
      "-c",
      script,
    ],
    { encoding: "utf8", timeout: 3600_000, maxBuffer: 16 * 1024 * 1024 },
  );
  if (run.error) spawnSync("docker", ["rm", "-f", name], { timeout: 30000 });
  writeFileSync(
    join(logs, "verifier.log"),
    (run.stdout ?? "") + (run.stderr ?? ""),
  );
  if (run.error) throw run.error;
  const read = (file: string) => readFileSync(join(logs, file), "utf8").trim();
  if (!existsSync(join(logs, "output.json")))
    throw new Error("No verifier results. See " + join(logs, "verifier.log"));
  const { tests: results } = JSON.parse(read("output.json"));
  if (!Array.isArray(results) || !results.length)
    throw new Error(
      "No tests were reported. Check run-script-stderr.txt in " + logs,
    );
  const passed = new Set<string>(
    results
      .filter((t: { status: string }) => t.status === "PASSED")
      .map((t: { name: string }) => t.name),
  );
  const failToPass = count(task.fail_to_pass, passed);
  const passToPass = count(task.pass_to_pass, passed);
  const reward = read("reward.txt");
  if (
    !/^[01]$/.test(reward) ||
    run.status !== 1 - Number(reward) ||
    (reward === "1") !==
      (failToPass.missing.length + passToPass.missing.length === 0)
  )
    throw new Error("Inconsistent verifier results in " + logs);
  return {
    reward: Number(reward),
    applies: read("apply.rc") === "0",
    failToPass,
    passToPass,
  };
}
