import {withKernel} from '../../../benchmark/test/kernel.js';
import fs from 'node:fs';
import path from 'node:path';
import {tmpdir} from 'node:os';
const root=import.meta.dirname;
const read=p=>JSON.parse(fs.readFileSync(p,'utf8'));
const source=path.resolve(root,'../../swe-sources');
const old=path.resolve(root,'../swe-logs');
const logs=fs.readdirSync(old).filter(f=>f.endsWith('.json')).sort();
const save=(file,o)=>fs.writeFileSync(file,JSON.stringify(o,null,2));
async function main(i) {
  const task=read(path.join(old,logs[i]));
  const records=task.rounds.flatMap(r=>r.results).filter(x=>['grep','glob'].includes(x.name));
  const folder=fs.mkdtempSync(path.join("/out",'offline-'+i+'-'));
  console.log({folder,i});
  await withKernel(async({workspace,client,command})=>{
    const policy=await client.call('policy.show',{},30000);
    console.log({i,workspace,installed:!!policy.installed});
    if(!policy.installed) await client.call('policy.install',{id:policy.ceiling.id,version:policy.version,base_version:policy.version,resources:policy.ceiling.resources},30000);
    const pids={};let k=0;
    for(const {name,arguments:args,error} of records){
      let {pid,with_model,...body}=args;
      if(!pids[name])pids[name]=String((await command('process','start','tools.'+name)).processes[0].pid);
      const begin=Date.now();
      let result;
      try{let value=await command('load','tool',pids[name],'--',JSON.stringify(body));result=typeof value==='string'?JSON.parse(value):value}
      catch(err){result={error:String(err),success:false}}
      let item={i,k,name,body,oldError:error,missingPid:pid===undefined,elapsedMs:Date.now()-begin,result};
      save(path.join(folder,k+'.json'),item);
      console.log(i,k++,name,item.elapsedMs,result.success,result.count,result.error, result.partial);
      if(!result.success || process.env.FIRST_ONLY) break;
    }
  },{source:path.join(source,task.base_commit)})
}
await Promise.all(process.argv.slice(2).map(i=>main(Number(i))));
