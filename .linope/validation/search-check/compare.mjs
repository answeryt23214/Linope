import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
const root=import.meta.dirname;
const read=f=>JSON.parse(fs.readFileSync(f,'utf8'));
const all=[];
for (const arg of process.argv.slice(2)) {
  const folder=path.resolve(root,arg);
  const index=Number(path.basename(folder).split('-')[1]);
  const dir=path.join(root,'../swe-logs');
  const old=read(path.join(dir,fs.readdirSync(dir).find(n=>n.startsWith('0'+(index+1))&&n.endsWith('.json'))));
  const base=path.resolve(root,'../../swe-sources',old.base_commit);
  const listings=new Map();
  for(const f of fs.readdirSync(folder).filter(p=>p.endsWith('.json')).sort()){
    const {i,k,name,body,missingPid,elapsedMs,result}=read(path.join(folder,f));
    const key=JSON.stringify({name,body});
    const source=path.join(base,body.path??'.');
    const single=fs.statSync(source).isFile();
    const ref=single?path.dirname(source):source;
    const expected=listings.get(key)??[];
    if(!listings.has(key)){
      const list=spawnSync('rg',['--files','--hidden','--no-ignore','--no-config','--glob',name==='glob'?body.pattern:body.include??'**/*'],{cwd:ref,encoding:'utf8',maxBuffer:8388608});
      if(list.error)throw list.error;
      assert.ok([0,1].includes(list.status),list.stderr);
      const names=single?[path.basename(source)]:list.stdout.split(/\r?\n/).filter(Boolean).map(s=>s.replaceAll('\\','/'));
      for(let rel of names){
        if(/(^|\/)\.(git|hg|svn|linope)(\/|$)/.test(rel))continue;
        if(name==='glob'){
          expected.push(rel);
        }else{
          const rx=new RegExp(body.pattern);
          let txt;try{txt=new TextDecoder('utf8',{fatal:true,ignoreBOM:true}).decode(fs.readFileSync(path.join(ref,rel)))}catch(e){if(e.code==='ERR_ENCODING_INVALID_ENCODED_DATA')continue;throw e}
          txt.split(/\r\n|\r|\n/).forEach((s,i)=>{if(rx.test(s))expected.push(rel+':'+(i+1)+':'+s)});
        }
      }
      listings.set(key,expected);
    }
    assert.equal(result.success,true,JSON.stringify(result).slice(0,200));
    let actual=name==='glob'?result.files:Object.entries(result.matches).flatMap(([f,lines])=>lines.map(({line,text})=>f+':'+line+':'+text));
    const wanted=new Set(expected), bad=actual.filter(m=>!wanted.has(m));
    console.log(i,k,name,elapsedMs,actual.length,expected.length,bad.slice(0,2));
    assert.equal(bad.length,0);
    assert.equal(new Set(actual).size,Math.min(100,wanted.size));
    if(name==='glob')assert.equal(result.total,wanted.size);
    if(wanted.size>100)assert.ok(result.truncated);
    all.push({i,k,name,body,missingPid,elapsedMs,matches:actual.length,reference:expected.length,truncated:result.truncated});
  }
}
if(all.length===13)fs.writeFileSync(path.join(root,'offline-summary.json'),JSON.stringify(all,null,2));
