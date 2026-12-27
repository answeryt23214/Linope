import fs from "node:fs";
import {join,resolve} from "node:path";
const root=import.meta.dirname;
const images=JSON.parse(fs.readFileSync(join(root,"images.json")));
const catalog=JSON.parse(fs.readFileSync(resolve(root,"../../../benchmark/SWE-bench_Pro/swe-bench_pro.json"))).test;
const revision="66f92766bba642462d4bbe5479e83f91f9211862";
export function progress(){
  const results=[];
  const absent=[];
  for(let i=0;i<images.length;i++){
    const key=String(i+1).padStart(2,"0");
    const log=join(root,key+".log");
    if(!fs.existsSync(log))continue;
    const match=fs.readFileSync(log,"utf8").match(/swe-score-[A-Za-z0-9]{6}/);
    if(!match){absent.push(i+1);continue}
    const d=match[0],f=join(root,d,"summary.json");
    if(!fs.existsSync(f)){absent.push(i+1);continue}
    const summary=JSON.parse(fs.readFileSync(f));
    const row=summary.results[0],entry=catalog.find(c=>c.docker_image===images[i]);
    if(summary.total!==1||summary.revision!==revision||row.index!==i||row.instance_id!==entry.instance_id||row.base_commit!==entry.base_commit||row.docker_image!==images[i]) throw Error("metadata mismatch at "+key);
    if(row.correct!==null && (row.model!=="deepseek-flash"||row.agent!=="deepseek-harness"||row.patchSource!=="workspace"||!row.tls||!row.blocked||row.correct!==(row.official.reward===1)))throw Error("condition mismatch at "+key);
    results.push({...row,folder:d});
  }
  const passed=results.filter(x=>x.correct===true).length,failed=results.filter(x=>x.correct===false).length,errors=results.length-passed-failed;
  const total=images.length,finished=results.length;
  const summary={revision,total,finished,passed,failed,errors,accuracy:passed+failed===total?passed/total:null,solveMs:results.reduce((a,r)=>a+(r.solveMs||0),0),verifyMs:results.reduce((a,r)=>a+(r.verifyMs||0),0),absent};
  fs.writeFileSync(join(root,"progress.json"),JSON.stringify({...summary,results},null,2)+"\n");
  return {...summary,results};
}
if(resolve(process.argv[1])===import.meta.filename){
  const {results,...s}=progress();
  console.log(s);
  console.table(results.map(r=>({question:r.index+1,repo:r.repo,correct:r.correct,bytes:r.patchBytes,solve:Math.round(r.solveMs/1000),verify:Math.round(r.verifyMs/1000),calls:r.calls,error:r.error?.slice(0,90)})));
}
