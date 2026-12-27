import {readdir} from 'node:fs/promises';import {spawnSync} from 'node:child_process';import {join} from 'node:path';import {fileURLToPath} from 'node:url';
const root=fileURLToPath(new URL('../dist/',import.meta.url));
async function discover(folder){const found=[];for(const entry of await readdir(folder,{withFileTypes:true})){const path=join(folder,entry.name);if(entry.isDirectory())found.push(...await discover(path));else if(/\.test\.(js|mjs)$/.test(entry.name))found.push(path);}return found;}
const files=await discover(root);if(!files.length)throw new Error('No migrated capability tests were discovered');
const result=spawnSync(process.execPath,['--test','--test-timeout=45000',...files],{stdio:'inherit',windowsHide:true});process.exitCode=result.status??1;
