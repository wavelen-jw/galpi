import type {Inputs} from "./entry";
import type {Link} from "./member";

export const ttl=2*60*60*1000;
export type Draft={expires:number;version:string;values:Inputs};
export type Revision={id:string;revision:string};
export type Choice=Draft&{slot?:Revision};
type Envelope=Revision&{expires:number;iv:Uint8Array<ArrayBuffer>;body:ArrayBuffer};
const codec=new TextEncoder();
export const prefix="galpi:intake:draft:1:";
export async function draftScope(link:Link,owner:string,trial:boolean){
  const data=codec.encode(JSON.stringify([owner,trial,link.doc,link.token]));
  const digest=await crypto.subtle.digest("SHA-256",data);
  return prefix+Array.from(new Uint8Array(digest),n=>n.toString(16).padStart(2,"0")).join("");
}
export function valid(d:Draft,now=Date.now()){
  return !!d&&Number.isSafeInteger(d.expires)&&d.expires>now&&d.expires<=now+ttl
    &&typeof d.version==="string"&&!!d.values&&typeof d.values==="object"&&!Array.isArray(d.values)
    &&Object.values(d.values).every(v=>typeof v==="string");
}

// The invitation contains a server-generated 256-bit secret. No recoverable key,
// password, user id, file or link is placed in the persistent browser database.
export async function draftKey(link:Link,scope:string){
  if(!/^[0-9a-f]{64}$/.test(link.token))throw Error("draft_token");
  const subtle=crypto.subtle;
  const secret=await subtle.importKey("raw",codec.encode(link.token),"HKDF",false,["deriveKey"]);
  return subtle.deriveKey({name:"HKDF",hash:"SHA-256",salt:codec.encode(scope),
    info:codec.encode(JSON.stringify(["galpi-submission-v1",link.password||""]))},secret,
    {name:"AES-GCM",length:256},false,["encrypt","decrypt"]);
}
function params({id,revision,expires,iv}:Omit<Envelope,"body">){
  return {name:"AES-GCM",iv,additionalData:codec.encode(JSON.stringify([id,revision,expires]))};
}
export async function seal(key:CryptoKey,id:string,d:Draft):Promise<Envelope>{
  const {expires,version,values}=d;
  const meta={id,expires,revision:crypto.randomUUID(),iv:crypto.getRandomValues(new Uint8Array(12))};
  const body=await crypto.subtle.encrypt(params(meta),key,codec.encode(JSON.stringify({expires,version,values})));
  return {...meta,body};
}
export async function unseal(key:CryptoKey,record:Envelope):Promise<Choice>{
  const data=await crypto.subtle.decrypt(params(record),key,record.body);
  const draft=JSON.parse(new TextDecoder().decode(data));
  if(!valid(draft)||draft.expires!==record.expires)throw Error("draft_expired");
  return {...draft,slot:{id:record.id,revision:record.revision}};
}

// Resolve only once IndexedDB has committed. No crypto or network await inside
// the transaction, so two tabs cannot both replace the same revision.
function transact<T>(fn:(store:IDBObjectStore,finish:(result:T)=>void)=>void){
  return new Promise<T>((resolve,reject)=>{
    const req=indexedDB.open("galpi-submission-drafts",1);
    req.onupgradeneeded=()=>req.result.createObjectStore("drafts",{keyPath:"id"}).createIndex("expires","expires");
    let blocked=false;
    req.onerror=req.onblocked=()=>{blocked=true;reject(Error("draft_storage"));};
    req.onsuccess=()=>{
      const db=req.result;
      try{
        if(blocked)return;
        const tx=db.transaction("drafts","readwrite");
        let value:T;
        tx.oncomplete=()=>resolve(value);
        tx.onabort=()=>reject(Error("draft_storage"));
        fn(tx.objectStore("drafts"),result=>{value=result;});
      }catch(e){reject(e);}finally{db.close();}
    };
  });
}
export async function drafts(scope:string,key:CryptoKey){
  const items=await transact<Envelope[]>((store,finish)=>{
    const expired=store.index("expires").openKeyCursor(IDBKeyRange.upperBound(Date.now()));
    expired.onsuccess=()=>{
      const c=expired.result;
      if(c){store.delete(c.primaryKey);c.continue();}
    };
    const req=store.getAll(IDBKeyRange.bound(scope+".",scope+".\uffff"));
    req.onsuccess=()=>finish(req.result);
  });
  const opened=await Promise.allSettled(items.filter(item=>item.expires>Date.now()).map(item=>unseal(key,item)));
  const choices=opened.flatMap(item=>item.status==="fulfilled"?[item.value]:[]).sort((a,b)=>b.expires-a.expires);
  return {choices,unreadable:choices.length!==opened.length};
}
export async function persist(scope:string,key:CryptoKey,d:Draft,slot?:Revision):Promise<{slot:Revision;fork:boolean}>{
  const id=slot?.id??scope+"."+crypto.randomUUID();
  const record=await seal(key,id,d);
  const saved=await transact<boolean>((store,finish)=>{
    if(!slot){store.add(record);finish(true);return;}
    const req=store.get(id);
    req.onsuccess=()=>{
      if(req.result?.revision!==slot.revision){finish(false);return;}
      store.put(record);finish(true);
    };
  });
  if(saved)return {slot:{id,revision:record.revision},fork:false};
  const copy=await persist(scope,key,d);
  return {...copy,fork:true};
}
export function remove(slot:Revision){
  return transact<boolean>((store,finish)=>{
    const req=store.get(slot.id);
    req.onsuccess=()=>{
      if(req.result?.revision===slot.revision){store.delete(slot.id);finish(true);}
      else finish(!req.result);
    };
  });
}

// Never silently resume a snapshot that another tab replaced or discarded.
export async function currentRevision(slot:Revision,key:CryptoKey){
  const record=await transact<Envelope|undefined>((store,finish)=>{
    const req=store.get(slot.id);
    req.onsuccess=()=>finish(req.result);
  });
  if(!record||record.revision!==slot.revision||record.expires<=Date.now())return false;
  await unseal(key,record);
  return true;
}

// Switching off persistence must not delete the only usable copy on a quota
// failure or a browser silently refusing session storage.
export function writeTab(storage:Storage,scope:string,d:Draft){
  const encoded=JSON.stringify(d);
  storage.setItem(scope,encoded);
  if(storage.getItem(scope)!==encoded)throw Error("draft_tab");
}
