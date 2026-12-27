import {
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  readdirSync,
  writeFileSync,
} from "node:fs";
import { join, resolve } from "node:path";
import { parseArgs } from "node:util";
import {
  extractDiff,
  prepare,
  revision,
  verify,
  type Task,
} from "../../benchmark/test/swe-verifier.ts";

const ids = [
  "instance_NodeBB__NodeBB-b1f9ad5534bb3a44dab5364f659876a4b7fe34c1-vnan",
  "instance_NodeBB__NodeBB-f9ce92df988db7c1ae55d9ef96d247d27478bc70-vf2cf3cbd463b7ad942381f1c6d077626485a1e9e",
  "instance_ansible__ansible-5c225dc0f5bfa677addeac100a8018df3f3a9db1-v173091e2e36d38c978002990795f66cfc0af30ad",
  "instance_ansible__ansible-77658704217d5f166404fc67997203c25381cb6e-v390e508d27db7a51eece36bb6d9698b63a5b638a",
  "instance_ansible__ansible-935528e22e5283ee3f63a8772830d3d01f55ed8c-vba6da65a0f3baefda7a058ebbd0a8dcafb8512f5",
  "instance_ansible__ansible-949c503f2ef4b2c5d668af0492a5c0db1ab86140-v0f01c69f1e2528b935359cfe578530722bca2c59",
  "instance_ansible__ansible-bec27fb4c0a40c5f8bbcf26a475704227d65ee73-v30a923fb5c164d6cd18280c02422f75e611e8fb2",
  "instance_ansible__ansible-de01db08d00c8d2438e1ba5989c313ba16a145b0-vba6da65a0f3baefda7a058ebbd0a8dcafb8512f5",
  "instance_element-hq__element-web-1077729a19c0ce902e713cf6fab42c91fb7907f1-vnan",
  "instance_element-hq__element-web-27139ca68eb075a4438c18fca184887002a4ffbc-vnan",
  "instance_element-hq__element-web-6205c70462e0ce2e1e77afb3a70b55d0fdfe1b31-vnan",
  "instance_element-hq__element-web-6961c256035bed0b7640a6e5907652c806968478-vnan",
  "instance_flipt-io__flipt-0fd09def402258834b9d6c0eaa6d3b4ab93b4446",
  "instance_flipt-io__flipt-2ce8a0331e8a8f63f2c1b555db8277ffe5aa2e63",
  "instance_flipt-io__flipt-8bd3604dc54b681f1f0f7dd52cbc70b3024184b6",
  "instance_flipt-io__flipt-af7a0be46d15f0b63f16a868d13f3b48a838e7ce",
  "instance_flipt-io__flipt-c6a7b1fd933e763b1675281b30077e161fa115a1",
  "instance_flipt-io__flipt-cd18e54a0371fa222304742c6312e9ac37ea86c1",
  "instance_flipt-io__flipt-f36bd61fb1cee4669de1f00e59da462bfeae8765",
  "instance_future-architect__vuls-2c84be80b65d022c262956cd26fc79d8bb2f7010",
  "instance_future-architect__vuls-878c25bf5a9c9fd88ac32eb843f5636834d5712d",
  "instance_gravitational__teleport-3ff19cf7c41f396ae468797d3aeb61515517edc9-vee9b09fb20c43af7e520f57e9239bbcf46b7113d",
  "instance_gravitational__teleport-769b4b5eec7286b7b14e179f2cc52e6b15d2d9f3-v626ec2a48416b10a88641359a169d99e935ff037",
  "instance_gravitational__teleport-af5e2517de7d18406b614e413aca61c319312171-vee9b09fb20c43af7e520f57e9239bbcf46b7113d",
  "instance_gravitational__teleport-b5d8169fc0a5e43fee2616c905c6d32164654dc6",
  "instance_gravitational__teleport-c1b1c6a1541c478d7777a48fca993cc8206c73b9",
  "instance_internetarchive__openlibrary-00bec1e7c8f3272c469a58e1377df03f955ed478-v13642507b4fc1f8d234172bf8129942da2c2ca26",
  "instance_internetarchive__openlibrary-0d13e6b4bf80bced6c0946b969b9a1b6963f6bce-v76304ecdb3a5954fcf13feb710e8c40fcf24b73c",
  "instance_internetarchive__openlibrary-111347e9583372e8ef91c82e0612ea437ae3a9c9-v2d9a6c849c60ed19fd0858ce9e40b7cc8e097e59",
  "instance_internetarchive__openlibrary-30bc73a1395fba2300087c7f307e54bb5372b60a-v76304ecdb3a5954fcf13feb710e8c40fcf24b73c",
  "instance_internetarchive__openlibrary-3f7db6bbbcc7c418b3db72d157c6aed1d45b2ccf-v430f20c722405e462d9ef44dee7d34c41e76fe7a",
  "instance_internetarchive__openlibrary-630221ab686c64e75a2ce253c893c033e4814b2e-v93c53c13d5f9b383ebb411ee7750b49dcd1a34c6",
  "instance_internetarchive__openlibrary-92db3454aeaa02f89b4cdbc3103f7e95c9759f92-v2c55207218fb8a0138425cbf7d9675272e240b90",
  "instance_internetarchive__openlibrary-b67138b316b1e9c11df8a4a8391fe5cc8e75ff9f-ve8c8d62a2b60610a3c4631f5f23ed866bada9818",
  "instance_internetarchive__openlibrary-f8cc11d9c1575fdba5ac66aee0befca970da8d64-v13642507b4fc1f8d234172bf8129942da2c2ca26",
  "instance_navidrome__navidrome-c90468b895f6171e33e937ff20dc915c995274f0",
  "instance_protonmail__webclients-01b519cd49e6a24d9a05d2eb97f54e420740072e",
  "instance_protonmail__webclients-09fcf0dbdb87fa4f4a27700800ee4a3caed8b413",
  "instance_protonmail__webclients-1501eb765873b2884b6f1944fd242ecfc9d6b103",
  "instance_protonmail__webclients-3f22e2172cbdfd7b9abb2b1d8fd80c16d38b4bbe",
  "instance_protonmail__webclients-51742625834d3bd0d10fe0c7e76b8739a59c6b9f",
  "instance_protonmail__webclients-5d2576632037d655c3b6a28e98cd157f7e9a5ce1",
  "instance_protonmail__webclients-6e1873b06df6529a469599aa1d69d3b18f7d9d37",
  "instance_protonmail__webclients-708ed4a299711f0fa79a907cc5847cfd39c0fc71",
  "instance_protonmail__webclients-8142704f447df6e108d53cab25451c8a94976b92",
  "instance_protonmail__webclients-c5a2089ca2bfe9aa1d85a664b8ad87ef843a1c9c",
  "instance_protonmail__webclients-c8117f446c3d1d7e117adc6e0e46b0ece9b0b90e",
  "instance_qutebrowser__qutebrowser-1a9e74bfaf9a9db2a510dc14572d33ded6040a57-v2ef375ac784985212b1805e1d0431dc8f1b3c171",
  "instance_qutebrowser__qutebrowser-233cb1cc48635130e5602549856a6fa4ab4c087f-v35616345bb8052ea303186706cec663146f0f184",
  "instance_qutebrowser__qutebrowser-ef5ba1a0360b39f9eff027fbdc57f363597c3c3b-v363c8a7e5ccdf6968fc7ab84a2053ac78036691d",
];

type Item = Task & {
  repo: string;
  base_commit: string;
  problem_statement: string;
  requirements: string;
  interface: string;
};

const source = new URL("../../benchmark/SWE-bench_Pro/swe-bench_pro.json", import.meta.url);
const catalog = JSON.parse(readFileSync(source, "utf8")).test as Item[];
const byId = new Map(catalog.map((item) => [item.instance_id, item]));
const items = ids.map((id) => {
  const item = byId.get(id);
  if (!item) throw new Error(`Missing instance ${id}`);
  return item;
});
// tsx benchmark/test/swe-bench-pro.ts --replay .linope/validation/swe-logs 0 1 2 --recount
// --recount adds a separate diagnostic. It never changes the official score.
const { values, positionals: indices } = parseArgs({
  options: { replay: { type: "string" }, recount: { type: "boolean" } },
  allowPositionals: true,
});
const { replay: input, recount } = values;
const replay = input !== undefined;
if (replay && !input.trim()) throw new Error("Expected --replay <directory>");
if (indices.some((i) => !/^\d+$/.test(i) || !items[Number(i)]))
  throw new Error("Invalid argument or question index");
const saved = new Map<
  string,
  { base_commit: string; final: string; file: string }
>();
if (input) {
  for (const file of readdirSync(input).filter((f) => f.endsWith(".json"))) {
    const record = JSON.parse(readFileSync(join(input, file), "utf8"));
    if (!ids.includes(record.instance_id) || typeof record.final !== "string")
      continue;
    if (saved.has(record.instance_id))
      throw new Error("Duplicate prediction for " + record.instance_id);
    saved.set(record.instance_id, {
      base_commit: record.base_commit,
      final: record.final,
      file,
    });
  }
}
const selected = indices.length
  ? [...new Set(indices.map(Number))]
  : items.flatMap((item, i) =>
      !replay || saved.has(item.instance_id) ? [i] : [],
    );
if (!selected.length) throw new Error("No matching saved predictions");
for (const i of selected) {
  const item = items[i];
  if (!/^[0-9a-f]{40}$/.test(item.base_commit))
    throw new Error("Invalid base commit");
  if (replay && saved.get(item.instance_id)?.base_commit !== item.base_commit)
    throw new Error(
      "Missing prediction or mismatched commit for " + item.instance_id,
    );
}


const problem = (item: Item) =>
  [
    `Repository: ${item.repo}`,
    item.problem_statement,
    item.requirements,
    item.interface,
  ]
    .filter((part) => part.trim())
    .join("\n\n");

const root = resolve(import.meta.dirname, "../../.linope");
const validation = join(root, "validation");
mkdirSync(validation, { recursive: true });
const output = mkdtempSync(join(validation, "slice-"));
console.log({ output, revision, replay });

import {withKernel} from "../../benchmark/test/kernel.ts";
import {appendFileSync,cpSync} from "node:fs";
import {setTimeout as sleep} from "node:timers/promises";
import {unlinkSync} from "node:fs";
const seed=join(output,"seed");
mkdirSync(join(seed,".linope"),{recursive:true});
writeFileSync(join(seed,".linope","sandbox.json"),JSON.stringify({provider:{id:"sandbox.policy",sha256:"495b6aa4d0b55203294e398f5963f3b96990be6960f372c028515796e08e8115"},mode:"workspace-write"}));
let credential;
try{
await withKernel(async({workspace,client,command})=>{
 const key=readFileSync(join(root,"..",".env"),"utf8").split(/\r?\n/).find(l=>l.startsWith("OPENAI_API_KEY="));
 if(!key)throw Error("Missing model credential");
 const file=join(workspace,".env");
 writeFileSync(file,key+"\n",{flag:"wx",mode:0o600});credential=file;
 await command("load","env",".env");
 await command('model','use','model.openai_chat_model'); const jobs=[];
 for(const i of selected){
 const item=items[i], name=i?'B':'A';
 cpSync(join(root,'swe-sources',item.base_commit),join(workspace,name),{recursive:true});
 const {processes:[{pid}]}=await command('process','start','context_scheduler.linope_scheduler');
 jobs.push({name,pid,id:crypto.randomUUID(),item});
 }
 const snap=await client.call('kernel.snapshot');
 let seq=snap.seq;
 const log=(o)=>appendFileSync(join(output,'trace.jsonl'),JSON.stringify({at:Date.now(),...o})+'\n');
 const meta={workspace,epoch:snap.epoch,cores:snap.model.cores,configured:snap.model.configured,jobs:jobs.map(({name,pid,id,item})=>({name,pid,id,task:item.instance_id}))};
 log(meta);console.log(meta);
 const active=new Set(),start=performance.now();
 function send({name,pid,id,item}){
 active.add(id);
 const argv=['load','tool',String(pid),'with','model','--','Workspace subdirectory: '+name+'/\n'+problem(item)];
 const t=performance.now()-start;
 const result=client.call('command.execute',{argv,request_id:id},120000);
 log({name,t});console.log(name,t);
 return result.then(v=>{writeFileSync(join(output,name+'.json'),JSON.stringify(v));console.log(name,'done')},e=>{log({name,error:String(e)});console.log(name,String(e).slice(0,300))}).finally(()=>active.delete(id));
 }
 const a=send(jobs[0]);await sleep(Math.ceil(1000-performance.now()+start));const b=send(jobs[1]);
 let prev='';
 while(active.size&&performance.now()-start<90000&&!existsSync(join(output,'stop'))){
 const page=await client.call('kernel.events',{seq});
 if(page.need_snapshot){log({gap:true});seq=(await client.call('kernel.snapshot')).seq}
 else for(const e of page.events){seq=e.seq;log({e});const k=e.kind+' '+e.request_id;if(k!==prev){console.log(Math.round(performance.now()-start),k);prev=k}}
 await sleep(160);
 }
 for(const request_id of active)await client.call('kernel.cancel',{request_id}).catch(()=>{});
 await Promise.all([a,b]);
},{source:seed});}finally{if(credential)unlinkSync(credential)}

