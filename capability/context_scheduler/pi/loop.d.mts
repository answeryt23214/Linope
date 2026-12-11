import type {JsonObject} from '../../types.js';
export interface PiOptions{cwd?:string;agentDir?:string;question?:string;askModel:(messages:JsonObject[],tools:JsonObject[])=>Promise<{text:string;toolCalls:JsonObject[]}>;onProgress?:(text:string)=>void;openAuthorization?:(url:string)=>void;waitForRedirect?:(signal?:AbortSignal)=>Promise<string|undefined>;preamble?:string;session?:PiSession}
export interface PiSession{prompt(question:unknown):Promise<string>;readonly messages:unknown[];close():Promise<void>}
export function openPiSession(options:PiOptions):Promise<PiSession>;
export function runWithPiTools(options:PiOptions&{question:string}):Promise<string>;
export function parseModelTurn(raw:unknown):{text:string;toolCalls:JsonObject[]};
export function fixedSystem(page:unknown):string|undefined;
export function isolatedAgentDir():string;
