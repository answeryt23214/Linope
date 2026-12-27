import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
const install = "/opt/linope";
const version = JSON.parse(fs.readFileSync(install+"/node_modules/@deepseek-ai/dsh/package.json")).version;
if (version !== "0.3.0-rc.4" || model !== "deepseek-flash" || host !== "api.deepseek.com" || port !== 443)
  throw Error("DSH configuration differs from the benchmark");
const result = {agent:"deepseek-harness",version,model,host,port,network:native?"harbor-allowlist":"none+socket",tls:true,blocked,toolCounts:{},calls:0};
const safe = s=>s.replaceAll(secret,"[redacted]");
fs.writeFileSync("/tmp/dsh-events.jsonl","");
try {
  if (!job.check) {
    const args = [install+"/node_modules/@deepseek-ai/dsh/lib/bin.js","headless","--patch",install+"/headless.yml","--json","--permission-mode","workspace-write","--approval-policy","never","-"];
    const start = performance.now();
    const proc = spawn(process.execPath,args,{cwd,env:{...process.env,DSH_HOME:"/tmp/dsh-home",DSH_TELEMETRY_DISABLED:"1",DEEPSEEK_API_KEY:secret},timeout:job.budget*1000,killSignal:"SIGKILL"});
    const complete = new Promise((resolve,reject)=>{proc.once("close",(code,signal)=>resolve({code,signal}));proc.once("error",reject)});
    let stderr="", final, lastError;
    proc.stderr.setEncoding("utf8").on("data",s=>stderr+=s);
    proc.stdin.on("error",()=>{});
    proc.stdin.end(job.problem);
    for await (const line of createInterface({input:proc.stdout})){
      const redacted = safe(line);
      fs.appendFileSync("/tmp/dsh-events.jsonl",redacted+"\n");
      let event;
      try { event=JSON.parse(redacted); } catch { continue }
      if (event.type==="final") final=event;
      if (event.type==="error") lastError=redacted;
      if (event.type==="tool_call"){
        result.calls++;
        result.toolCounts[event.tool]=(result.toolCounts[event.tool]||0)+1;
      }
    }
    const {code,signal}=await complete;
    result.solveMs=Math.round(performance.now()-start);
    result.final=final?.text??"";
    result.session=final?.sessionId;
    if (stderr) fs.appendFileSync("/tmp/dsh-events.jsonl",JSON.stringify({type:"stderr",text:safe(stderr)})+"\n");
    if (code!==0||final?.reason?.kind!=="completed")
      result.error=safe(["DSH",signal==="SIGKILL"?"timeout":signal??code,JSON.stringify(final?.reason),lastError,stderr.slice(-800)].join(" ")).slice(0,1400);
  }
  process.stdout.write(JSON.stringify(result));
} finally {bridge?.close()}

