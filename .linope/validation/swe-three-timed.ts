import { withKernel } from "../../benchmark/test/kernel.ts";
import { turn_from_payload } from "../../capability/model/model_runtime/blocks.ts";
import { readLpFile } from "../../capability/scripts/lp.mjs";
import { kernelBinary } from "../../scripts/kernel-service.mjs";
import { readFileSync, mkdirSync, mkdtempSync, writeFileSync, appendFileSync, cpSync } from "node:fs";
import { join, resolve } from "node:path";
import { parseEnv } from "node:util";
import { setTimeout as delay } from "node:timers/promises";
import { randomUUID, createHash } from "node:crypto";

const t0 = performance.now(), wall = new Date().toISOString();
const repo = resolve(import.meta.dirname,"../..");
const read = (p:string) => readFileSync(join(repo,p),"utf8");
const card = (await readLpFile(join(repo,"plugins/model.openai_chat_model.lp"))).descriptor.model.card;
if (card.base_url !== "https://api.deepseek.com" || card.model !== "deepseek-flash" || card.api_key_env !== "OPENAI_API_KEY") throw Error("Unexpected model card");
const key = parseEnv(read(".env"))[card.api_key_env];
if (!key) throw Error("Missing credential");
const policy = JSON.parse(read(".linope/sandbox.json"));
if (policy.provider.sha256 !== createHash("sha256").update(readFileSync(join(repo,"plugins/sandbox.policy.lp"))).digest("hex") || policy.mode !== "workspace-write") throw Error("Check project sandbox configuration");
const script = read("benchmark/test/swe-bench-pro.ts");
const ids = [...script.matchAll(/"(instance_[^"]+)"/g)].slice(0,3).map(m=>m[1]);
const catalog = JSON.parse(read("benchmark/SWE-bench_Pro/swe-bench_pro.json")).test;
const items = ids.map(id=>catalog.find((x:any)=>x.instance_id===id));
const out = mkdtempSync(join(import.meta.dirname,"swe-three-"));
const seed = join(out,"seed");
mkdirSync(join(seed,".linope"),{recursive:true});
writeFileSync(join(seed,".linope/sandbox.json"),JSON.stringify(policy));
const now = () => +(performance.now()-t0).toFixed(3);
const log = (event:string,fields:any) => {
  const row = {event,at:new Date().toISOString(),ms:now(),...fields};
  appendFileSync(join(out,"events.jsonl"),JSON.stringify(row)+"\n");
  console.log(JSON.stringify(row));
};
const summary:any = {wall,model:card.model,endpoint:card.base_url,binary:kernelBinary(repo),runs:[]};
const save = () => writeFileSync(join(out,"timing.json"),JSON.stringify(summary,null,2));
log("start",{out,...summary});
async function batch(label:string,indices:number[]) {
  const dir = join(out,label);
  mkdirSync(dir);
  const run:any = {label,begin:now(),jobs:[]};
  summary.runs.push(run);
  await withKernel(async ({workspace,client,command}) => {
    run.workspace = workspace;
    log("init",{label,workspace});
    for (const i of indices) {
      const {base_commit,instance_id,repo:repository}=items[i];
      if (!/^[0-9a-f]{40}$/.test(base_commit)) throw Error("Invalid base");
      const sub = "Q"+(i+1);
      cpSync(join(repo,".linope/swe-sources",base_commit),join(workspace,sub),{recursive:true,force:false,errorOnExist:true});
      run.jobs.push({index:i,sub,base_commit,instance_id,repo:repository,request_id:randomUUID()});
    }
    await client.call("secrets.set",{name:card.api_key_env,value:key});
    await command("model","use","model.openai_chat_model");
    for (const job of run.jobs) {
      const {processes:[{pid}]}=await command("process","start","context_scheduler.linope_scheduler");
      job.pid=pid;
    }
    const snap=await client.call("kernel.snapshot");
    run.epoch=snap.epoch;
    run.cores=snap.model.cores;
    log("ready",{label,epoch:run.epoch,cores:run.cores,pids:run.jobs.map(j=>j.pid)});
    const pending:Promise<void>[]=[];
    let previous:number|undefined;
    for (const job of run.jobs) {
      const item=items[job.index];
      const problem=[`Repository: ${item.repo}`,item.problem_statement,item.requirements,item.interface].filter(p=>p.trim()).join("\n\n");
      const argv=["load","tool",String(job.pid),"with","model","--","Workspace subdirectory: "+job.sub+"/\n"+problem];
      const params={argv,request_id:job.request_id};
      if(previous!==undefined) {
        const due=previous+1000;
        const pause=due-performance.now();
        if(pause>2) await delay(Math.floor(pause-1));
        while(performance.now()<due) {}
      }
      const sent=performance.now();
      const result=client.call("command.execute",params,7_200_000);
      job.sent=+(sent-t0).toFixed(3);
      job.intervalMs=previous===undefined?null:+(sent-previous).toFixed(3);
      previous=sent;
      const onEnd=()=>{job.returned=now();job.solveMs=+(job.returned-job.sent).toFixed(3)};
      pending.push(result.then(answer=>{
        onEnd();
        const final=typeof answer==="string"?answer:turn_from_payload(answer)?.text();
        if(typeof final!=="string") throw Error("No final answer");
        job.answerLength=final.length;
        writeFileSync(join(dir,job.sub+".json"),JSON.stringify({...job,final},null,2));
        log("answered",{label,q:job.sub,solveMs:job.solveMs,chars:final.length});
      }).catch(err=>{
        if(job.returned===undefined) onEnd();
        job.error=String(err).replaceAll(key,"[redacted]").slice(0,400);
        log("failed",{label,q:job.sub,afterMs:job.solveMs,error:job.error});
      }).finally(save));
      log("submitted",{label,q:job.sub,pid:job.pid,sent:job.sent,intervalMs:job.intervalMs,request:job.request_id});
      save();
    }
    await Promise.all(pending);
    run.solveMs=+(Math.max(...run.jobs.map(j=>j.returned))-run.jobs[0].sent).toFixed(3);
    log("batch_returned",{label,solveMs:run.solveMs});
  },{source:seed});
  run.end=now();
  save();
}
await batch("first",[0,1,2]);
if(summary.runs[0].jobs.every(j=>j.error)) throw Error("All requests failed, check kernel diagnostics");
await batch("repeat",[0]);
summary.totalMs=now();
summary.firstToLastMs=+(summary.runs[1].jobs[0].returned-summary.runs[0].jobs[0].sent).toFixed(3);
save();
log("complete",{totalMs:summary.totalMs,firstToLastMs:summary.firstToLastMs});
