export type Link={doc:string;token:string;password:string;version:string}
export type Receipt={filename:string;organization:string;id:string;time:number;number:number;review:boolean};
export type SubmissionState={version:string;latest?:{hash:string;number:number;confirmed?:boolean;receipt?:Receipt}};
export type PacketFile=SubmissionState&{file:string;portable:boolean;title:string;name:string;previous:boolean;model?:string;replaced?:boolean;uploadOnly?:boolean}
export type Invitation=Omit<Link,"version">;
export type Launch={picker?:boolean;requestLeave?:()=>void;account?:string;cases?:boolean;editing:(active:boolean)=>void;trial?:boolean;guest?:boolean;manage?:boolean;invitation?:Invitation;file?:File;refs?:File[];author?:boolean;model:string;close:()=>void;
  collect:(file:File,manifest:string)=>void;editor:(file:File)=>Promise<void>;
  api:(path:string,init?:RequestInit)=>Promise<Response>};
export let host:Launch;
export function bind(value:Launch){host=value;}
export function traceNote(response?:Response){
  const id=response?.headers.get("X-Galpi-Trace")??"";
  return /^[0-9a-f]{24}$/.test(id)?" (작업번호 "+id+")":"";
}
export function draftSaveError(error:unknown){
  const {status,trace}=(error??{}) as {status?:number;trace?:string};
  const reason=status===401?"로그인이 만료됐습니다. 사본을 내려받은 뒤 다시 로그인하세요.":
    status===403?"이 계정의 저장 권한을 확인하세요. 작성본은 PC에 저장할 수 있습니다.":
    status===413?"계정의 저장 한도를 확인하세요.":
    status===422?"서식 파일의 이름과 형식, 크기를 확인하세요.":
    status===429?"다른 저장 작업이 끝난 뒤 다시 시도하세요.":"";
  if(reason)return "초안을 저장하지 못했습니다. "+reason+(trace||"");
  return "초안 저장 여부를 확인하지 못했습니다. PC에 사본을 저장하고 연결이 복구되면 내 계정의 초안을 확인하세요."+(trace||"");
}
export async function api(path:string,data?:unknown){
  const res=await host.api(path,data===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
  if(!res.ok)throw Object.assign(Error((res.status===429?"다른 서식을 저장하고 있습니다. 잠시 뒤 다시 시도하세요.":res.status===409?"자료가 변경되었습니다. 다시 열어 주세요.":res.status===413?"저장 한도를 확인하세요.":"이용 권한과 입력 내용을 확인하세요.")+traceNote(res)),{status:res.status,trace:traceNote(res)});
  // Responses come from the parent window. Recreate records in the SDK realm for canonical digests.
  return JSON.parse(await res.text());
}
export function fromPacket(p:PacketFile){
  return new File([p.portable?p.file:Uint8Array.from(atob(p.file),c=>c.charCodeAt(0))],p.title+(p.portable?".galpi":".hwpx"));
}
export function collect(file:string){
  const {document,...manifest}=JSON.parse(file);
  host.collect(new File([Uint8Array.from(atob(document),c=>c.charCodeAt(0))],manifest.title+".hwpx"),JSON.stringify(manifest));
}

// Only an opaque submission nonce and pre-submit stamp survive a tab reload.
// Never keep a raw invitation, name, file, digest or receipt in this journal.
const pendingPrefix="galpi:intake:pending:1:";
const pendingLifetime=2*60*60*1000;
type Attempt={attempt:string;version:string;expires:number};
const inProgress=new Map<string,Attempt>();
export function submissionJournal(scope:string){
  const key=pendingPrefix+scope;
  function clear(){
    inProgress.delete(key);
    try{sessionStorage.removeItem(key);}catch{/* Storage unavailable. */}
  }
  function read():Attempt|undefined{
    let saved=inProgress.get(key);
    if(!saved)try{
      const raw=sessionStorage.getItem(key);
      if(raw)saved=JSON.parse(raw);
    }catch{/* Storage unavailable or invalid. */}
    if(saved&&typeof saved.attempt==="string"&&/^[a-f0-9]{32}$/.test(saved.attempt)
      &&typeof saved.version==="string"&&/^[a-f0-9]{64}$/.test(saved.version)
      &&Number.isSafeInteger(saved.expires)&&saved.expires>Date.now()&&saved.expires<=Date.now()+pendingLifetime)
      return saved;
    clear();
  }
  function remember(version:string,attempt:string){
    const entry={version,attempt,expires:Date.now()+pendingLifetime};
    if(inProgress.size>=32)inProgress.delete(inProgress.keys().next().value!);
    inProgress.set(key,entry);
    try{sessionStorage.setItem(key,JSON.stringify(entry));}catch{/* Memory fallback. */}
  }
  function forget(attempt:string){
    if(read()?.attempt===attempt)clear();
  }
  return {read,remember,forget};
}

function outdated(){
  return Object.assign(Error("판본이나 제출 상태가 변경됐습니다. 현재 사본을 내려받은 뒤 링크를 다시 여세요."),{status:409});
}
export async function submissionStatus(proof:Link&{attempt:string},response?:Response):Promise<SubmissionState>{
  try{return await api("/status",proof);}
  catch(e){
    const {status:code,trace=""}=e as {status?:number;trace?:string};
    if(code===410||code===423)throw Object.assign(Error("링크가 회수되었거나 취합이 마감됐습니다. 작성본을 보관하고 담당자에게 접수 여부를 확인하세요."+trace),{status:code});
    if(code===401||code===403)throw Object.assign(Error("제출 권한을 확인할 수 없습니다. 현재 사본을 보관하고 계정과 입장 암호를 확인하세요."+trace),{status:code});
    if(code&&code<500)throw e;
    throw Error("서버 접수 상태를 확인하지 못했습니다. 연결을 확인하고 같은 사본으로 다시 시도하세요. 전송 전에 먼저 접수 여부를 확인합니다."+(trace||traceNote(response)),{cause:e});
  }
}

// /receive uses the *current* edition, whereas the receipt proof includes the
// *original* edition. Resolve the latter before showing a recovered receipt.
export async function recoverReceipt(link:Link,scope:string){
  const journal=submissionJournal(scope);
  const saved=journal.read();
  if(!saved)return;
  const state=await submissionStatus({...link,version:saved.version,attempt:saved.attempt});
  if(link.version!==state.version)throw outdated();
  if(state.latest?.confirmed&&state.latest.receipt){
    journal.forget(saved.attempt);
    return state.latest.receipt;
  }
  if(state.version!==saved.version)journal.forget(saved.attempt);
}
export function submissionDecision(state:SubmissionState,version:string,sha:string){
  if(state.latest?.confirmed){
    if(state.latest.hash!==sha||!state.latest.receipt)throw outdated();
    return {receipt:state.latest.receipt,repeat:false};
  }
  if(state.version!==version)throw outdated();
  return {receipt:undefined,repeat:state.latest?.hash===sha};
}

// Opening a previously received packet is not authorization to read a local
// draft. Check the live invitation and edition again at each restore boundary.
export async function draftAccessIssue(link:Link){
  try{
    const current=await api("/status",link);
    return /^[a-f0-9]{64}$/.test(link.version)&&current.version===link.version
      ?"": "판본이나 제출 상태가 바뀌었습니다. 작성 링크를 다시 여세요.";
  }catch(e){
    const code=(e as {status?:number}).status;
    if(code===401||code===403||code===404||code===410||code===423)
      return "링크가 만료되었거나 작성 권한이 없습니다. 초안을 열 수 없습니다. 담당자에게 확인하세요.";
    return "작성 권한을 확인하지 못했습니다. 연결이 복구되면 다시 확인합니다.";
  }
}
