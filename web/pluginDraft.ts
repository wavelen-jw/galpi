// Never serialize the frame, ticket, conversation, a pending action or an entire page.
export type Fields=Record<string,string|boolean>;
export type WorkState=Record<string,unknown>;
export type Draft={link?:{key:string;revision:string;title:string};fields:Fields;updated:number;group?:string;state?:WorkState;excerpt?:string};
const prefix="galpi:plugin-work:v1:";
const limit=262144,slots=16;
export const storageError="이 탭에 임시저장할 수 없습니다. 브라우저 저장 공간을 확인하세요.";
export const tooLarge="입력값과 작업 결과가 256 KiB 또는 입력란 128개를 넘어 최근 변경을 저장하지 못했습니다.";
export const invalidWork="앱이 보낸 작업 형식이나 민감한 항목을 확인하세요. 최근 결과를 저장하지 못했습니다.";
const fieldKey=/^(?:text|search|number|date|time|datetime-local|week|month|range|color|checkbox|radio|textarea|select-one|select-multiple):(?:id:[a-zA-Z0-9_!~*'().%-]+|name:[a-zA-Z0-9_!~*'().%-]+:\d+|position:\d+)$/;

export function validFields(fields:unknown):fields is Fields {
  if(!fields||typeof fields!=="object"||Array.isArray(fields))return false;
  const entries=Object.entries(fields);
  return entries.length<=128 && entries.every(([key,value])=>
    key.length<=256&&fieldKey.test(key)&&(typeof value==="boolean"||(typeof value==="string"&&value.length<=60000)));
}

// postMessage supports more than JSON. Refuse binary objects, cycles, nonfinite
// numbers, and credential keys before a message can enter browser storage.
const sensitive=/__proto__|^constructor$|^prototype$|password|passcode|passwd|^pwd$|secret|token|credential|api[-_]?key|authorization|cookie|session[-_]?id|private[-_]?key|비밀번호|인증키|암호|주민등록번호/i;
export function validState(state:unknown):state is WorkState {
  if(!state||typeof state!=="object"||Array.isArray(state)||!Object.hasOwn(state,"v"))return false;
  const version=(state as WorkState).v;
  if(typeof version!=="number"||!Number.isSafeInteger(version)||version<1)return false;
  let budget=limit;
  function check(value:unknown,depth:number):boolean{
    if(depth>20||--budget<0)return false;
    if(typeof value==="string")return (budget-=value.length)>=0;
    if(typeof value==="number")return Number.isFinite(value);
    if(!value||typeof value!=="object")return value===null||typeof value==="boolean";
    if(Array.isArray(value)){
      if(value.length>budget||Object.keys(value).length!==value.length)return false;
      return value.every(v=>check(v,depth+1));
    }
    if(Object.getPrototypeOf(value)!==Object.prototype)return false;
    return Object.entries(value).every(([k,v])=>(budget-=k.length)>=0&&!sensitive.test(k)&&check(v,depth+1));
  }
  return check(state,0);
}
export const workPrefix=(account:string)=>prefix+encodeURIComponent(account)+":";
export type PreviousDraft={version:number;key:string;draft:Draft};
// Only the current authenticated launch supplies handles. Do not infer access
// by scanning for similar app names, version numbers or library work groups.
export function previousDrafts(account:string,handles:{version:number;resume:string}[],current:string){
  const records:PreviousDraft[]=[];
  for(const {version,resume} of handles){
    if(!/^[a-f0-9]{64}$/.test(resume)||resume===current)continue;
    const key=workPrefix(account)+resume;
    const draft=readDraft(key);
    if(draft)records.push({key,version,draft});
  }
  return records.sort((a,b)=>b.draft.updated-a.draft.updated);
}
// Match the account quota. Tab-only receipts and grouping data have a
// separate small allowance and must not displace a valid draft.
function fits({fields,state,excerpt,updated}:Draft,raw:string){
  const bytes=new TextEncoder().encode(raw).length;
  return bytes<=limit||(bytes<=limit+1024&&
    new TextEncoder().encode(JSON.stringify({fields,state,excerpt,updated})).length<=limit);
}
export function readDraft(key:string):Draft|null|undefined{
  try{
    const raw=sessionStorage.getItem(key);
    if(raw===null)return null;
    if(raw.length>limit+1024)return;
    const {fields,updated,state,excerpt,group,link}=JSON.parse(raw);
    if(!fits({fields,state,excerpt,updated},raw))return;
    const savedLink=typeof link?.key==="string"&&typeof link.revision==="string"&&typeof link.title==="string"?link:undefined;
    if(!validFields(fields)||!Number.isFinite(updated)||(state!==undefined&&!validState(state))
      ||(excerpt!==undefined&&typeof excerpt!=="string")||(group!==undefined&&typeof group!=="string"))return;
    if(Object.keys(fields).length||state||excerpt)return {fields,updated,state,excerpt,group,link:savedLink};
  }catch{/* Keep the app usable when storage is disabled. */}
}
export function writeDraft(key:string,draft:Draft):string{
  if(!validFields(draft.fields)||new TextEncoder().encode(draft.excerpt??"").length>65536)return tooLarge;
  if(privateData([draft.fields,draft.state,draft.excerpt]))return privacyWarning;
  try{
    const raw=JSON.stringify(draft);
    if(!fits(draft,raw))return tooLarge;
    if(sessionStorage.getItem(key)===null){
      const keys=Object.keys(sessionStorage).filter(k=>k.startsWith(prefix));
      if(keys.length>=slots)return "이 탭의 임시저장 16개가 가득 찼습니다. 기존 작업을 보관한 뒤 불필요한 임시저장을 삭제하세요.";
    }
    sessionStorage.setItem(key,raw);
    return "";
  }catch{return storageError;}
}

// The library only sees timestamps for current installations. Reading the
// actual data requires a fresh ticket for the exact account and login.
export function recentWork(account:string):Map<string,number>{
  const groups=new Map<string,number>();
  try{
    for(const key of Object.keys(sessionStorage)){
      if(!key.startsWith(workPrefix(account)))continue;
      const draft=readDraft(key);
      if(draft?.group)groups.set(draft.group,Math.max(draft.updated,groups.get(draft.group)??0));
    }
  }catch{/* No tab storage. */}
  return groups;
}
export function removeDrafts(){
  try{
    for(const key of Object.keys(sessionStorage))if(key.startsWith(prefix))sessionStorage.removeItem(key);
  }catch{/* Storage disabled. */}
}

export const privacyWarning="개인정보·인증정보로 보이는 값이 있습니다. 해당 값을 지우거나 익명화하세요.";
const contact=/(?:^|\D)(?:01[016789][- ]?\d{3,4}[- ]?\d{4}|\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])[- ]?[1-8]\d{6})(?!\d)|[\w.+-]{1,64}@[\w.-]{1,120}\.[a-z]{2,}|(?:계좌(?:번호)?|카드번호|account[_ -]?number)["' :：=]{0,12}\d[\d -]{7,24}|(?:api[_-]?key|access[_-]?token|password|비밀번호|secret)["']?\s*[:=]\s*["']?[^\s"']{4,}|bearer\s+[a-z0-9_.-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY/i;
export function privateData(value:unknown,depth=0):boolean{
  if(depth>24)return true;
  if(typeof value==="string")return contact.test(value);
  if(Array.isArray(value))return value.some(v=>privateData(v,depth+1));
  if(value&&typeof value==="object")return Object.entries(value).some(([k,v])=>
    (v!==null&&v!==""&&/^(계좌번호|주민등록번호|카드번호|휴대전화|연락처|이메일|email|phone|bankaccount(number)?|accountnumber|password|token|apikey|secret)$/i.test(k.replace(/[-_ ]/g,"")))||
    contact.test(k)||privateData(v,depth+1));
  return false;
}
