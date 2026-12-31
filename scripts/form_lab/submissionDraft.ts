import {useEffect,useState} from "react";
import {hash} from "../../web/editorBinding";
import {host,type Link} from "./member";
import type {Inputs} from "./entry";

const prefix="galpi:intake:draft:1:", ttl=2*60*60*1000;
type RecordData={expires:number;version:string;values:Inputs};

// The host checks access again before creating a writer. Never persist the URL,
// password, attachment, reference text or editor payload with input values.
async function scope(link:Link) {
  const owner=host.account||"";
  const data=JSON.stringify([owner,!!host.trial,link.doc,link.token]);
  return prefix+await hash(new TextEncoder().encode(data).buffer);
}
function read(key:string):RecordData|undefined{
  const raw=sessionStorage.getItem(key);
  if(!raw)return;
  try{
    const r=JSON.parse(raw);
    if(r.expires>Date.now()&&r.expires<=Date.now()+ttl&&typeof r.version==="string"&&r.values
      &&Object.values(r.values).every(v=>typeof v==="string"))return r;
  }catch{/* Incomplete writes are not drafts. */}
  sessionStorage.removeItem(key);
}
export async function clearSubmissionDraft(link:Link){
  try{
    const key=await scope(link);
    if(read(key)?.version===link.version)sessionStorage.removeItem(key);
  }catch{/* Storage may be disabled. */}
}
export function matching(values:Inputs,names:string[]){
  return Object.fromEntries(names.filter(n=>Object.hasOwn(values,n)).map(n=>[n,values[n]]));
}

export function useSubmissionDraft(link:Link|undefined,values:Inputs,sent:boolean){
  const [key,setKey]=useState("");
  const [previous,offer]=useState<RecordData>();
  const [message,note]=useState("");
  useEffect(()=>{
    if(!link)return;
    let active=true;
    scope(link).then(k=>{
      if(!active)return;
      for(const name of Object.keys(sessionStorage))if(name.startsWith(prefix))read(name);
      offer(read(k));setKey(k);
    }).catch(()=>{if(active)note("이 탭에 임시 저장할 수 없습니다. 사본을 내려받으세요.");});
    return ()=>{active=false;};
  },[link]);
  useEffect(()=>{
    if(!key||!previous)return;
    const id=window.setTimeout(()=>{
      try{read(key);}catch{/* Storage disabled during this session. */}
      offer(undefined);
    },Math.max(0,previous.expires-Date.now()));
    return ()=>window.clearTimeout(id);
  },[key,previous]);
  useEffect(()=>{
    if(!key||!link||sent||previous)return;
    try{
      if(Object.values(values).some(v=>v.trim())){
        sessionStorage.setItem(key,JSON.stringify({expires:Date.now()+ttl,version:link.version,values}));
        note("입력값 임시 저장됨 · 이 탭에서 2시간");
      }else{
        sessionStorage.removeItem(key);
        note("이 탭에 입력값만 2시간 보관합니다. 온편집 수정은 사본으로 저장하세요.");
      }
    }catch{
      note("최근 입력을 저장하지 못했습니다. 이전 저장값만 복원될 수 있으니 사본을 내려받으세요.");
    }
  },[key,link,values,previous,sent]);
  return {previous,message,finish:()=>offer(undefined)};
}
