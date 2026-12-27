import fs from "node:fs";
import {join,resolve} from "node:path";
import {spawn,spawnSync} from "node:child_process";
import {setTimeout as sleep} from "node:timers/promises";
import {progress} from "./progress.mjs";
const dir=import.meta.dirname;
const file=name=>join(dir,name);
const images=JSON.parse(fs.readFileSync(file("images.json")));
const old=new Set(fs.readFileSync(file("existing.txt"),"utf8").trim().split(/\r?\n/).map(l=>l.split(" ")[0]));
const image=n=>images[n-1], key=n=>String(n).padStart(2,"0");
if(images.length!==50||old.size!==11||images.some(x=>!/^ghcr\.io\/scaleapi\/swe-bench_pro-v2:instance_[a-zA-Z0-9_.-]+$/.test(x))) throw Error("image list mismatch");
const free=()=>{const x=fs.statfsSync(dir);return Math.floor(x.bavail*x.bsize/1e9)};
function event(phase,n,extra={}){
 const entry={time:new Date().toISOString(),phase,n,freeGB:free(),...extra};
 fs.appendFileSync(file("batch.jsonl"),JSON.stringify(entry)+"\n");
 console.log(JSON.stringify(entry));
}
const inspect=n=>spawnSync("docker",["image","inspect","--format","{{.Id}}",image(n)],{windowsHide:true,encoding:"utf8",timeout:30000}).stdout?.trim();
const run=(cmd,args,log,mode="a")=>new Promise((ok,bad)=>{
 const fd=fs.openSync(file(log),mode);
 const p=spawn(cmd,args,{cwd:resolve(dir,"../../.."),windowsHide:true,stdio:["ignore",fd,fd],env:process.env});
 fs.closeSync(fd);p.on("error",bad);p.on("close",ok);
});
const ready=[],queue=[],newIds=new Map(),running=new Set(),pulling=new Set();
const failed=[];
const paired=resolve(dir,"../swe50-RLY7BA");
const twin=JSON.parse(fs.readFileSync(join(paired,"manifest.json"))).q;
const ds=JSON.parse(fs.readFileSync(resolve(dir,"../../../benchmark/SWE-bench_Pro/swe-bench_pro.json"))).test;
if(twin.length!==50||!twin.every((r,i)=>r.docker_image===images[i]&&r.base_commit===ds.find(t=>t.instance_id===r.id)?.base_commit&&r.index===i))throw Error("comparison mismatch");
const otherDir=fs.readFileSync(join(paired,"score.txt"),"utf8").trim();
function inUse(n){
  try{
    const done=JSON.parse(fs.readFileSync(join(otherDir,"results.json"))).length;
    return n>done&&n<=done+3;
  }catch{return true}
}
let stop=false;
const explicit=process.argv.slice(2).map(Number);
const list=explicit.length?explicit:images.map((_,i)=>i+1);
const cached=spawnSync("docker",["image","ls","ghcr.io/scaleapi/swe-bench_pro-v2","--format","{{.Tag}}"],{encoding:"utf8",windowsHide:true});
if(cached.status!==0)throw Error("docker unavailable");
const tags=new Set(cached.stdout.trim().split(/\r?\n/));
for(const n of list){
  if(!(Number.isInteger(n)&&n>=1&&n<=50))throw Error("incorrect question");
  if(fs.existsSync(file(key(n)+".log")))continue;
  if(tags.has(image(n).split(":")[1])){
    ready.push(n);
    if([7,8].includes(n)&&!old.has(image(n).split(":")[1])&&fs.readFileSync(file("pull-"+(n-1)+".log"),"utf8").includes("Downloaded newer image for "+image(n)))newIds.set(n,inspect(n));
  }else queue.push(n);
}
async function pull(n){
  const begin=Date.now();pulling.add(n);
  try{
    const exists=inspect(n);
    for(let count=1;count<=3;count++){
      event("pull",n,{count});
      const rc=await run("docker",["pull","--platform","linux/amd64",image(n)],"pull-"+(n-1)+".log");
      const id=inspect(n);
      if(id && rc===0){
        if(!exists&&!old.has(image(n).split(":")[1]))newIds.set(n,id);
        ready.push(n);event("ready",n,{imageMs:Date.now()-begin,id});return;
      }
      if(free()<14)break;
      await sleep(count*10000);
    }
    failed.push(n);event("pull-error",n);
  }finally{pulling.delete(n)}
}
async function solve(n){
  running.add(n);
  const stamp=Date.now();
  try{
    event("start",n);
    const rc=await run(process.execPath,["--import","tsx",file("swe-dsh.ts"),String(n-1)],key(n)+".log","wx");
    const {results,finished,passed,errors}=progress(),r=results.find(x=>x.index===n-1);
    if(!r||r.correct==null){
      failed.push(n);event("error",n,{rc,finished,errors,message:r?.error?.slice(0,130)});
      if(failed.length>=3||/401|402|balance|insufficient|authentication/i.test(r?.error??""))stop=true;
      return;
    }
    event("scored",n,{finished,passed,errors,ok:r.correct,solveMs:r.solveMs,verifyMs:r.verifyMs,ms:Date.now()-stamp});
    if(newIds.get(n)&&!inUse(n)&&!old.has(image(n).split(":")[1])&&inspect(n)===newIds.get(n)){
      const rc=await run("docker",["image","rm",image(n)],"image-cleanup.log");
      event("release",n,{rc});
    }
  }finally{running.delete(n)}
}
event("batch",null,{ready,queue});
progress();
while(running.size||pulling.size||(!stop&&(queue.length||ready.length))){
  if(fs.existsSync(file("pause")))stop=true;
  if(!stop){
    while(ready.length&&running.size<2&&free()>=9)solve(ready.shift()).catch(e=>{event("fatal",null,{error:String(e)});stop=true});
    while(queue.length&&pulling.size<2&&ready.length+pulling.size<2&&free()>= (pulling.size?40:23))
      pull(queue.shift()).catch(e=>{event("fatal",null,{error:String(e)});stop=true});
    if(!running.size&&!pulling.size&&(ready.length||queue.length)){stop=true;event("disk",null)}
  }
  if(running.size||pulling.size)await sleep(4000);
}
const {results,...summary}=progress();
event("end",null,{stopped:stop,failed,queue,ready,...summary});

