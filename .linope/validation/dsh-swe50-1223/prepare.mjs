import fs from "node:fs";
import {resolve,join} from "node:path";
import {createHash} from "node:crypto";
const out=import.meta.dirname;
const root=resolve(out,"../../..");
let s=fs.readFileSync(join(root,"benchmark/test/swe-bench-pro.ts"),"utf8");
const sha=s=>createHash("sha256").update(s).digest("hex");
const srcHash=sha(s);
const dsh=fs.readFileSync(join(out,"dsh-runner.mjs"),"utf8");
function sub(a,b){
  if(s.split(a).length!==2)throw Error("source mismatch: "+a);
  s=s.replace(a,()=>b);
}
function block(a,b,v){
  const left=s.indexOf(a),right=s.indexOf(b,left);
  if(left<0||right<0) throw Error("missing benchmark section: "+a);
  s=s.slice(0,left)+v+s.slice(right);
}
s=s.replaceAll('"../../capability/', '"../../../capability/');
sub('"./swe-verifier.ts"', '"../../../benchmark/test/swe-verifier.ts"');
sub('"../SWE-bench_Pro/', '"../../../benchmark/SWE-bench_Pro/');
sub('const repoRoot = resolve(import.meta.dirname, "../..");','const repoRoot = resolve(import.meta.dirname, "../../..");');
sub('const root = resolve(import.meta.dirname, "../../.linope");','const root = join(repoRoot,".linope");');
sub('const output = mkdtempSync(join(validation, "swe-score-"));','const output = mkdtempSync(join(import.meta.dirname, "swe-score-"));');
block('function packagePlugins(', 'const relay =', 'function buildRuntime(destination: string) { return undefined; }\n\n');
block('import { randomUUID } from "node:crypto";','const job = JSON.parse','');
block('const service = new KernelService',String.fromCharCode(96)+';\n\n// Harbor',dsh);
sub('await env.download_file("/tmp/model.patch", paths.trial_dir / "model.patch")','await env.download_file("/tmp/model.patch", paths.trial_dir / "model.patch")\n            await env.download_file("/tmp/dsh-events.jsonl", paths.trial_dir / "events.jsonl")');
sub('bundle: join(scratch.path, "runtime.tar.gz")','bundle: join(import.meta.dirname, "runtime.tar.gz")');
fs.writeFileSync(join(out,"swe-dsh.ts"),s);
console.log({srcHash,adapted:sha(s),runner:sha(dsh)});

