import fs from "node:fs";
import path from "node:path";
import assert from "node:assert/strict";
const {join}=path, base=import.meta.dirname,d=path.dirname(base), original=join(base,"original"), target=join(d,"swe-score-EnPIfH");
const get=(...p)=>fs.readFileSync(join(...p),"utf8").trim();
const json=(...p)=>JSON.parse(get(...p));
const put=(p,data)=>{fs.writeFileSync(p+".next",JSON.stringify(data,null,2)+"\n");fs.renameSync(p+".next",p)};
const k=i=>String(i+1).padStart(2,"0");
const old=json(original,"summary.json"), summary=json(target,"summary.json"), current=json(target,"results.json");
assert.equal(old.errors,28);assert.equal(old.passed,22);assert.equal(old.total,50);assert.deepEqual(old.results,json(original,"results.json"));assert.deepEqual(current,summary.results);
const tasks=JSON.parse(fs.readFileSync(path.resolve(d,"../../../benchmark/SWE-bench_Pro/swe-bench_pro.json"),"utf8")).test;
function list(dir){return fs.readdirSync(dir,{recursive:true,withFileTypes:true}).filter(x=>x.isFile()).map(x=>path.relative(dir,join(x.parentPath,x.name))).sort()}
function same(a,b){
 const files=list(a);assert.deepEqual(list(b),files);
 for(let file of files)assert.ok(fs.readFileSync(join(a,file)).equals(fs.readFileSync(join(b,file))),file);
}
function verify(src,r){
 const i=r.index, n=k(i), prior=old.results[i], t=tasks.find(x=>x.instance_id===prior.instance_id);
 for(let key of ['index','instance_id','base_commit','docker_image','repo'])assert.equal(r[key],prior[key]);
 assert.equal(t.base_commit,r.base_commit);assert.equal(t.docker_image,r.docker_image);
 assert.equal(r.agent,'deepseek-harness');assert.equal(r.version,'0.3.0-rc.4');assert.equal(r.model,'deepseek-flash');assert.equal(r.host,'api.deepseek.com');assert.equal(r.blocked,true);assert.equal(r.tls,true);assert.equal(r.patchSource,'workspace');assert.ok(r.solveMs>0&&r.verifyMs>0);
 const capture=json(src,n+'.json'),ans=json(src,n,'answer.json');
 assert.equal(ans.error,undefined);assert.equal(ans.final,capture.final);assert.equal(capture.instance_id,r.instance_id);assert.equal(capture.index,i);assert.equal(capture.session,r.session);assert.equal(capture.patchBytes,r.patchBytes);
 const records=get(src,n,"events.jsonl").split(/\r?\n/).map(l=>JSON.parse(l)), end=records.findLast(x=>x.type==="final");
 assert.equal(end.reason.kind,'completed');assert.equal(end.sessionId,r.session);assert.equal(end.text,ans.final);assert.equal(records.filter(e=>e.type==='tool_call').length,r.calls);
 assert.equal(fs.statSync(join(src,n,"model.patch")).size,r.patchBytes);
 const v=join(src,n,"official");assert.equal(get(v,'reward.txt'),String(r.official.reward));assert.equal(r.official.applies,get(v,'apply.rc')==='0');assert.equal(r.correct,r.official.reward===1);
 const tests=json(v,'output.json').tests;assert.ok(tests.length>0);
 const ok=new Set(tests.filter(t=>t.status==='PASSED').map(t=>t.name));
 for(const [a,b] of [['fail_to_pass','failToPass'],['pass_to_pass','passToPass']]){
   const req=[...new Set(JSON.parse(t[a]))],missing=req.filter(x=>!ok.has(x));assert.deepEqual(r.official[b],{total:req.length,passed:req.length-missing.length,missing});
 }
 assert.equal(r.correct,r.official.failToPass.missing.length+r.official.passToPass.missing.length===0);
}
const updates=[], sources=summary.recovery?.sources||{};
for (let r of old.results){
 const i=r.index,n=k(i);
 if(r.correct===true){assert.deepEqual(current[i],r);same(join(original,n),join(target,n));assert.ok(fs.readFileSync(join(original,n+'.json')).equals(fs.readFileSync(join(target,n+'.json'))))}
 if(current[i].correct!==null) verify(target,current[i]);
 else assert.deepEqual(current[i],r);
}
for(let log of fs.readdirSync(base).filter(f=>/^(cached|index-\d+|again-[a-z0-9-]+)\.log$/.test(f))){
 const name=get(base,log).match(/swe-score-[a-zA-Z0-9]{6}/)?.[0];if(!name)continue;
 const src=join(d,name);if(!fs.existsSync(join(src,'results.json')))continue;
 const records=json(src,'results.json');
 if(fs.existsSync(join(src,'summary.json'))){let run=json(src,'summary.json');assert.equal(run.revision,old.revision);assert.equal(run.replay,false);assert.equal(run.check,false);assert.deepEqual(records,run.results);}
 else assert.ok(get(base,log).includes(old.revision));
 for(let r of records){
   let i=r.index,n=k(i);
   assert.equal(old.results[i].correct,null);
   if(r.correct===null)continue;
   if(current[i].correct!==null){assert.deepEqual(current[i],r);continue}
   verify(src,r);same(join(original,n),join(target,n));
   assert.ok(!fs.existsSync(join(target,n+'.json')));
   updates.push({r,src,name,n});current[i]=r;sources[i]=name;
 }
}
for(let {r,src,name,n} of updates){
 const store=join(base,"replaced");fs.mkdirSync(store,{recursive:true});
 fs.cpSync(join(src,n),join(base,"verified-"+n),{recursive:true,preserveTimestamps:true,errorOnExist:true,force:false});same(join(src,n),join(base,"verified-"+n));
 fs.renameSync(join(target,n),join(store,n));
 fs.renameSync(join(base,"verified-"+n),join(target,n));
 fs.copyFileSync(join(src,n+'.json'),join(target,n+'.json'),fs.constants.COPYFILE_EXCL);
 verify(target,r);console.log("replaced",r.index,r.correct,r.patchBytes,r.solveMs,name);
}
const passed=current.filter(r=>r.correct===true).length, failed=current.filter(r=>r.correct===false).length, errors=50-passed-failed, accuracy=errors?null:passed/50;
if(updates.length){
 const totalMs=current.reduce((t,r)=>t+r.elapsedMs,0),solveMs=current.reduce((t,r)=>t+(r.solveMs??0),0);
 const recovery={original:"../recovery-EnPIfH/original",sources,updatedAt:new Date().toISOString(),totalMsBasis:"Sum of the 50 retained elapsedMs values across runs. Parallel trials can overlap."};
 put(join(target,"results.json"),current);
 put(join(target,"summary.json"),{...summary,passed,failed,errors,accuracy,solveMs,totalMs,results:current,recovery});
}
assert.deepEqual(json(target,"results.json"),json(target,'summary.json').results);
console.log(JSON.stringify({passed,failed,errors,accuracy,replaced:Object.keys(sources).length,unchanged:22,pending:current.filter(r=>r.correct===null).map(r=>r.index)}));

