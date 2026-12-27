import {withKernel} from "./benchmark/test/kernel.js";
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
const read=f=>JSON.parse(fs.readFileSync(f,'utf8'));
const base='.linope/validation/swe-logs/';
const jobs=fs.readdirSync(base).filter(f=>f.endsWith('.json')).sort();
const key=fs.readFileSync(0,'utf8').trim();
function store(file,o){let txt=JSON.stringify(o,null,2);if(key)txt=txt.replaceAll(key,'[redacted]');fs.writeFileSync('/out/'+file,txt+'\n')}
function timings(workspace,index){
  const dir=workspace+'/.linope/file_system/';
  const file=dir+'index/catalog.json';
  const rows=fs.existsSync(file)?read(file).requests:[];
  const records=dir+'history/records/';
  const tools=[];
  for(const f of fs.readdirSync(records,{recursive:true}).filter(f=>f.endsWith('.json'))){
    const a=read(records+f);let m=a.message;
    if(m.body_ref)m=read(dir+'history/objects/'+m.body_ref+'.json');
    if(m.method==='tool'||m.params?.method==='tool'){
      const p=m.params?.params??m.params;
      tools.push({id:m.id,record:a.id,method:m.method,params:p?.pattern||p?.file_path||p?.path?p:undefined,producer:a.producer});
    }
  }
  store('timing-'+index+'.json',{rows,tools});
}
function rounds(workspace){
  let dir=workspace+'/.linope/file_system/history/';
  let rows=fs.readdirSync(dir+'records',{recursive:true}).filter(f=>f.endsWith('.json')).map(f=>{
    let b=read(dir+'records/'+f).message;
    if(b.body_ref)b=read(dir+'objects/'+b.body_ref+'.json');
    return b
  });
  let inputs=rows.filter(b=>b.method==='model'&&b.params?.params?.messages).sort((a,b)=>a.params.params.messages.length-b.params.params.messages.length);
  return inputs.map((b,i)=>{
    const msg=b.params.params, next=inputs[i+1]?.params?.params;
    const output=rows.find(x=>x.id===b.id&&x.result?.blocks)?.result;
    const tools=output?.blocks?.filter(b=>b.type==='tool-call')??[];
    return {round:i+1,messages:msg.messages,tools:msg.tools,response:output,results:tools.map(t=>{
       let content=next?.messages.find(m=>m.tool_call_id===t.id)?.content;
       let parsed;try{parsed=JSON.parse(content)}catch{}
       return {id:t.id,name:t.name,arguments:t.arguments,content,error:parsed?.error??null}
    })}
  });
}
async function solve(file){
 const {index,model,instance_id,base_commit,question,system}=read(base+file);
 assert.equal(model,'deepseek-flash');
 const source=path.resolve('.linope/swe-sources/',base_commit);
 const payload={question,catalog:['tools.read','tools.list_dir','tools.grep','tools.glob'].map(id=>({id})),extra_prompt:system.split('\n').at(-1)};
 console.log('preparing',index,model);
 await withKernel(async({workspace,command,client,ask})=>{
   const policy=await client.call('policy.show',{},30000);
   if(!policy.installed)await client.call('policy.install',{id:policy.ceiling.id,version:policy.version,base_version:policy.version,resources:policy.ceiling.resources},30000);
   await command('memory','backend','local','--path','memory-store');
   const cards=await command('model','list');
   const card=cards.find(c=>c.capability==='model.openai_chat_model');
   if(!card || new URL(card.base_url).origin!=='https://api.deepseek.com'||card.model!==model)throw Error('Unexpected model provider');
   console.log('ready',index,card.model,card.base_url,card.ready);
   if(!key){
     const prior=read('prior/'+file);
     const mapped={},data=[];let total=0;
     for(const round of prior.rounds){
       const begin=performance.now();
       const results=await Promise.all(round.results.map(async x=>{
         const {pid,with_model,...args}=x.arguments??{};
         const start=performance.now();
         let value,error;
         try{
           if(x.name==='process_list')value=await command('process','list');
           else if(x.name==='process_start'){
             value=await command('process','start',args.capability);
             mapped[JSON.parse(x.content).processes[0].pid]=String(value.processes[0].pid);
           }else if(x.name==='ping')value=await command('ping',mapped[pid]);
           else value=await command('load','tool',mapped[pid],'--',JSON.stringify(args));
           if(typeof value==='string' && value.startsWith('{'))value=JSON.parse(value);
           error=value?.error;
         }catch(e){error=String(e)}
         const elapsedMs=Math.round(performance.now()-start);
         const ref=x.content?.startsWith('{')?JSON.parse(x.content):{};
         const match=x.name==='read'?value?.content===ref.content:['grep','glob'].includes(x.name)?value?.count===ref.count:true;
         return {name:x.name,args,elapsedMs,error,expectedError:x.error,count:value?.count,expected:ref.count,match};
       }));
       if(results.length){const ms=Math.round(performance.now()-begin);total+=ms;data.push({round:round.round,ms,results});}
     }
     store('replay-'+index+'.json',{data,total});timings(workspace,index);
     console.log('replay',index,total,JSON.stringify(data.flatMap(r=>r.results).map(x=>[x.name,x.elapsedMs,x.match,x.error??x.count])));

     for(let n of ['tools.grep','tools.glob']){
       const pid=String((await command('process','start',n)).processes[0].pid);
       let deny=await command('load','tool',pid,'--',JSON.stringify({path:'../outside',pattern:'x'})).catch(e=>({success:false,error:String(e)}));
       if(typeof deny==='string')deny=JSON.parse(deny);
       assert.equal(deny.success,false);console.log(n,'denied',deny.error);
     }
     return;
   }
   await client.call('secrets.set',{name:card.api_key_env,value:key},30000);
   const used=await command('model','use','model.openai_chat_model');
   assert.equal(used.model,model);
   const start=Date.now();
   console.log('start',index,new Date().toISOString());
   let answer,error;
   try{answer=await ask(JSON.stringify(payload))}
   catch(e){error=String(e).replaceAll(key,'[redacted]')}
   const elapsedMs=Date.now()-start;
   timings(workspace,index);const raw=rounds(workspace);
   const stats={index,elapsedMs,rounds:raw.length,calls:raw.flatMap(r=>r.results).length,errors:raw.flatMap(r=>r.results).filter(x=>x.error).map(x=>[x.name,x.error]),input:raw.reduce((s,r)=>s+(r.response?.usage?.input??0),0),output:raw.reduce((s,r)=>s+(r.response?.usage?.output??0),0)};
   console.log(stats,error);
   store(file,{index,model,instance_id,base_commit,question,system:raw[0]?.messages[0]?.content,rounds:raw,final:answer,error,summary:stats});
   if(error||!answer||!raw.length)throw Error(error??'No answer');
 },{source})
}
const selected=process.argv.slice(2).map(Number);
if(!selected.length)throw Error('Need explicit indices');
await Promise.allSettled(selected.map(i=>solve(jobs[i]))).then(s=>{for(let r of s)if(r.status==='rejected'){console.error(key?String(r.reason).replaceAll(key,'[redacted]'):r.reason);process.exitCode=1}});
