import fs from 'node:fs';
import {join,resolve} from 'node:path';
import {tmpdir} from 'node:os';
import {parseEnv} from 'node:util';
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';

const root=import.meta.dirname;
const lib=join(root,'cli','node_modules','@deepseek-ai');
const cli=join(lib,'dsh','lib','bin.js');
const read=f=>fs.readFileSync(f,'utf8');
const version=JSON.parse(read(join(lib,'dsh','package.json'))).version;
const output=join(root,'predictions');
fs.mkdirSync(output,{recursive:true});
const patch=join(root,'headless.yml');
const model='deepseek-flash';
const prompt="The repository is in the current workspace. Inspect the relevant files using the available read-only tools. Return only the unified diff.";
const key=parseEnv(read(resolve(root,'../../../capability/.env'))).DEEPSEEK_API_KEY;
if(!key) throw Error('DeepSeek API key required');
const redact=s=>s.replaceAll(key,'<redacted>');
async function solve(label) {
  const {question,index,base_commit,instance_id,model:expected}=JSON.parse(read(join(root,'../swe-logs',label+'.json')));
  if(model!==expected || !/^[a-f0-9]{40}$/.test(base_commit))throw Error('Mismatched run metadata');
  const target=join(output,label+'.json');
  if(fs.existsSync(target)) throw Error('Already completed '+label);
  const logDir=fs.mkdtempSync(join(root,label+'-'));
  const home=join(logDir,'home');
  fs.mkdirSync(home);
  const cwd=fs.mkdtempSync(join(tmpdir(),'swe-dsh-'+index+'-'));
  fs.cpSync(resolve(root,'../../swe-sources',base_commit),cwd,{recursive:true});
  const args=[cli,'headless','--patch',patch,'--json','--permission-mode','read-only','--approval-policy','never','-'];
  const env={DSH_HOME:home,DSH_TELEMETRY_DISABLED:'1',DEEPSEEK_API_KEY:key};
  for(const [k,v] of Object.entries(process.env)) if(/^(SystemRoot|ComSpec|Path|PATHEXT|windir|ProgramFiles|ProgramFiles\(x86\)|TEMP|TMP|USERPROFILE|HOME|APPDATA|LOCALAPPDATA|SystemDrive|LANG|OS|PROCESSOR_ARCHITECTURE)$/i.test(k)) env[k]=v;
  const start=Date.now();
  console.log({label,version,model,cwd,logDir});
  const proc=spawn(process.execPath,args,{cwd,env,windowsHide:true,timeout:1200000});
  const done=new Promise((ok,bad)=>{proc.once('close',ok);proc.once('error',bad)});
  proc.stdin.on('error',()=>{});
  proc.stdin.end(question+'\n\n'+prompt);
  let final,stderr='',calls=0;
  proc.stderr.setEncoding('utf8').on('data',s=>stderr+=s);
  for await (const line of createInterface({input:proc.stdout})) {
    fs.appendFileSync(join(logDir,'events.jsonl'),redact(line)+'\n');
    let e;try{e=JSON.parse(line)}catch{continue}
    if(e.type==='final')final=e;
    if(e.type==='error') console.error(redact(line.slice(0,300)));
    if(e.type==='tool_call')console.log(label,++calls,e.tool);
  }
  const status=await done;
  fs.writeFileSync(join(logDir,'stderr.txt'),redact(stderr));
  if(status!==0 || final?.reason?.kind!=='completed'){
    console.error(redact(stderr).slice(-1050),status,JSON.stringify(final?.reason)?.slice(0,260));
    throw Error('Harness did not finish '+label);
  }
  const record={index,instance_id,base_commit,model,version,question,prompt,session:final.sessionId,logDir,calls,elapsedMs:Date.now()-start,final:redact(final.text)};
  fs.writeFileSync(target,JSON.stringify(record,null,2)+'\n');
  fs.writeFileSync(join(logDir,'answer.txt'),record.final);
  console.log(label,'completed',record.final.length,'chars',calls,'tool calls');
}
await Promise.all(process.argv.slice(2).map(solve));
