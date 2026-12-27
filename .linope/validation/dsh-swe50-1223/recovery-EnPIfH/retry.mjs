import fs from "node:fs";
import path from "node:path";
import {spawn,spawnSync} from "node:child_process";
import {setTimeout as delay} from "node:timers/promises";
const base=import.meta.dirname, d=path.dirname(base), root=path.resolve(d,"../../..");
const file=f=>path.join(base,f);
const prev=JSON.parse(fs.readFileSync(file("original/summary.json")));
const pref="ghcr.io/scaleapi/swe-bench_pro-v2:";
const prior=new Set(fs.readFileSync(file("before-images.txt"),"utf8").trim().split(/\r?\n/).map(x=>x.split(" ")[0]));
const jobs=process.argv.slice(2).map(Number);
const label=jobs.join("-"), images=JSON.parse(fs.readFileSync(path.join(d,"images.json")));
if(!jobs.length||jobs.length!==new Set(jobs).size||!jobs.every(i=>Number.isInteger(i)&&i>=0&&i<=49&&prev.results[i].correct===null&&images[i]===prev.results[i].docker_image&&images[i]===pref+prev.results[i].instance_id&&/^instance_[A-Za-z0-9_.-]+$/.test(prev.results[i].instance_id))) throw Error("invalid retry selection");
const py=path.join(root,".linope/harbor-python/Scripts/python.exe");
const free=()=>{let z=fs.statfsSync(base);return Math.floor(z.bavail*z.bsize/1e8)/10};
const event=(i,phase,details={})=>{const v=JSON.stringify({at:new Date().toISOString(),i,phase,freeGB:free(),...details});console.log(v);fs.appendFileSync(file("run-"+label+".jsonl"),v+"\n")};
const run=(cmd,args,log,settings={})=>new Promise((resolve,reject)=>{
  let fd=fs.openSync(file(log),"a");
  const p=spawn(cmd,args,{cwd:root,windowsHide:true,stdio:["ignore",fd,fd],env:{...process.env,HARBOR_PYTHON:py},...settings});
  fs.closeSync(fd);p.once("close",resolve);p.once("error",reject);
});
const docker=args=>spawnSync("docker",args,{cwd:root,windowsHide:true,encoding:"utf8",timeout:45000});
const inspect=i=>docker(["image","inspect","--format","{{.Id}}",images[i]]).stdout?.trim()||"";
const key=i=>String(i+1).padStart(2,"0");
const running=new Set();
let stop=false;
const big=i=>i>=36&&i<=46;
async function launch(i) {
  const image=images[i],log="index-"+i+".log";
  const stored=JSON.parse(fs.readFileSync(path.join(d,"swe-score-EnPIfH/results.json")));
  if(stored[i].correct!==null || fs.existsSync(file(log))) {event(i,"skip");return}
  const snapshot=inspect(i);let fresh="";
  if(!snapshot){
    if(docker(["version","--format","{{.Server.Version}}"]).status!==0) throw Error("Docker unavailable");
    for(let n=1;n<=3;n++){
      event(i,"pull",{n});
      const rc=await run("docker",["pull","--platform","linux/amd64",image],"pull-"+i+".log",{timeout:2400000});
      const id=inspect(i);
      if(!rc&&id){
        if(!prior.has(image)&&fs.readFileSync(file("pull-"+i+".log"),"utf8").includes("Downloaded newer image for "+image)) fresh=id;
        event(i,"ready",{id,temporary:!!fresh});break;
      }
      if(free()<9||n===3) {event(i,"pull-error",{rc});return}
      await delay(10000*n);
    }
  }
  if(free()<6){event(i,"low-disk");stop=true;return}
  if(fs.existsSync(file("pause"))){stop=true;return}
  event(i,"start");
  running.add(i);
  (async()=>{
    const rc=await run(process.execPath,["--import","tsx",path.join(d,"swe-dsh.ts"),String(i)],log);
    const output=fs.readFileSync(file(log),"utf8").match(/swe-score-[a-zA-Z0-9]{6}/)?.[0];
    const summary=output&&path.join(d,output,"summary.json");
    const result=summary&&fs.existsSync(summary)?JSON.parse(fs.readFileSync(summary)):null;
    const row=result?.results[0];
    if(!row||row.index!==i||row.instance_id!==prev.results[i].instance_id||row.correct==null||result.revision!==prev.revision||row.agent!=="deepseek-harness"||row.model!=="deepseek-flash"||row.correct!==(row.official?.reward===1)){
      event(i,"error",{rc,output,why:row?.error?.slice(0,100)});
      if(/401|402|balance|authentication|insufficient|quota/i.test(row?.error||""))stop=true;
      return;
    }
    event(i,"score",{rc,output,correct:row.correct,solveMs:row.solveMs,verifyMs:row.verifyMs});
    if(fresh&&!prior.has(image)&&inspect(i)===fresh) {
      const used=docker(["ps","-a","--filter","ancestor="+image,"--format","{{.ID}}"]);
      if(!used.status&&!used.stdout.trim()){
        const cleanup=await run("docker",["image","rm",image],"release-"+i+".log");
        event(i,"release",{rc:cleanup});
      }
    }
  })().catch(e=>{stop=true;event(i,"abort",{message:String(e).slice(0,150)})}).finally(()=>running.delete(i));
}
for(let i of jobs){
  while(!stop&&running.size>=(big(i)?1:2))await delay(4000);
  if(stop||fs.existsSync(file("pause")))break;
  while(!stop&&running.size&&free()<(big(i)?24:16))await delay(4000);
  if(stop||fs.existsSync(file("pause")))break;
  if(free()<(big(i)?10:8)){event(i,"low-disk");break}
  await launch(i);
}
while(running.size)await delay(3000);
event(null,"end");

