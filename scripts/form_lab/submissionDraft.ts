import {useEffect,useState} from "react";
import {draftAccessIssue,host,type Link} from "./member";
import {tabKey} from "./tabStorage";
import {decide} from "./decide";
import {currentRevision,writeTab,prefix,draftScope,draftKey,drafts,persist,remove,ttl,valid,type Choice,type Draft,type Revision} from "./draftVault";
import type {Inputs} from "./entry";

type Writer={
  scope:string;tab:string;key?:CryptoKey;slot?:Revision;queue:Promise<void>;closed?:boolean;fork?:boolean;
  preserveTab?:boolean;restored?:Draft;latest?:Draft;unsaved?:boolean;
};
const writers=new WeakMap<Link,Writer>();
const saveError="이 PC에 최신 입력을 저장하지 못했습니다. 이전 저장값만 남을 수 있으니 사본을 내려받으세요.";
const tabError="이 탭에 임시 저장할 수 없습니다. 사본을 내려받으세요.";
async function scope(link:Link) {
  return draftScope(link,host.account||"",!!host.trial);
}
function read(key:string):Draft|undefined{
  const raw=sessionStorage.getItem(key);
  if(!raw)return;
  try{
    const r=JSON.parse(raw);
    if(valid(r))return r;
  }catch{/* Incomplete writes are not drafts. */}
  sessionStorage.removeItem(key);
}
// Only remove the revision this editor submitted. A concurrent tab may already
// have saved a newer draft, or the user may be uploading a different PC file.
export async function clearSubmissionDraft(link:Link){
  const w=writers.get(link);
  let notice="";
  if(w){
    w.closed=true;
    await w.queue;
    try{
      if(w.slot&&!await remove(w.slot))notice="다른 탭의 수정본은 유지했습니다.";
    }catch{notice="이 PC의 암호화 초안을 지우지 못했습니다. 브라우저의 사이트 데이터를 확인하세요.";}
    writers.delete(link);
  }
  if(w&&!w.preserveTab)try{
    if(read(w.tab)?.version===link.version)sessionStorage.removeItem(w.tab);
  }catch{/* Session storage disabled. */}
  return notice;
}
export function matching(values:Inputs,names:string[]){
  return Object.fromEntries(names.filter(n=>Object.hasOwn(values,n)).map(n=>[n,values[n]]));
}

export function useSubmissionDraft(link:Link|undefined,values:Inputs,sent:boolean){
  const [writer,setWriter]=useState<Writer>();
  const [choices,offer]=useState<Choice[]>([]);
  const [persistent,enable]=useState(false);
  const [message,note]=useState("");
  const [warning,warn]=useState("");
  const [checking,check]=useState(!!link);
  const [accessIssue,block]=useState("");
  const blocked=!!accessIssue;
  const [busy,wait]=useState(false);
  const [revision,reload]=useState(0);
  const [changed,refresh]=useState(false);
  const [selected,select]=useState<string>();
  const previous=choices.find(c=>(c.slot?.id??"tab")===selected)??choices[0];
  useEffect(()=>{
    if(!link)return;
    let active=true;
    async function load(link:Link){
      check(true);block("");offer([]);select(undefined);warn("");setWriter(undefined);
      const denial=await draftAccessIssue(link);
      if(!active)return;
      if(denial){block(denial);check(false);return;}
      const k=await scope(link);
      const account=host.trial||host.guest?undefined:host.account;
      const w:Writer={scope:k,tab:tabKey(k,account),queue:Promise.resolve()};
      const saved:Choice[]=[];
      let issue="";
      try{
        const ownPrefix=tabKey(prefix,account);
        for(const name of Object.keys(sessionStorage))if(name.startsWith(ownPrefix))read(name);
        // Upgrade only the legacy key derived from this authorized link and account.
        const tab=read(w.tab)??(w.tab!==k?read(k):undefined);
        if(tab){
          saved.push(tab);
          if(w.tab!==k&&sessionStorage.getItem(k)!==null&&!sessionStorage.getItem(w.tab)){
            writeTab(sessionStorage,w.tab,tab);
            sessionStorage.removeItem(k);
          }
        }
      }catch{issue=tabError;}
      try{
        w.key=await draftKey(link,k);
        const vault=await drafts(k,w.key);
        saved.push(...vault.choices);
        if(vault.unreadable)issue="이 PC의 일부 암호화 초안을 열 수 없습니다. 작성 링크와 암호를 확인하세요.";
      }catch{issue="이 브라우저에서 암호화 초안을 확인하지 못했습니다. 사이트 데이터 저장 권한을 확인하세요.";}
      if(!active)return;
      writers.set(link,w);setWriter(w);warn(issue);
      offer(saved.filter(c=>valid(c)));check(false);
    }
    load(link).catch(()=>{if(active){warn(tabError);check(false);}});
    return ()=>{active=false;};
  },[link,revision]);
  useEffect(()=>{
    if((!blocked&&!previous)||busy)return;
    const online=()=>reload(n=>n+1);
    window.addEventListener("online",online);
    return ()=>window.removeEventListener("online",online);
  },[blocked,previous,busy]);

  useEffect(()=>{
    if(!writer||!choices.length)return;
    const next=Math.min(...choices.map(c=>c.expires));
    const id=window.setTimeout(()=>{
      for(const c of choices)if(!valid(c)){
        if(c.slot)void remove(c.slot).catch(()=>{});
        else try{read(writer.tab);}catch{/* Storage disabled. */}
      }
      offer(current=>current.filter(c=>valid(c)));
    },Math.max(0,next-Date.now()));
    return ()=>window.clearTimeout(id);
  },[writer,choices]);

  useEffect(()=>{
    if(!writer||writer.closed||!link||sent||previous||blocked||checking)return;
    const hasInput=Object.values(values).some(v=>v.trim());
    // Opening an unchanged draft in another tab must not create a second
    // revision, extend its lifetime or clobber an independent same-tab copy.
    const prior=writer.restored;
    writer.restored=undefined;
    const unchanged=prior&&prior.version===link.version&&Object.keys(values).length===Object.keys(prior.values).length
      &&Object.entries(values).every(([name,value])=>prior.values[name]===value);
    const d:Draft={expires:unchanged?prior.expires:Date.now()+ttl,version:link.version,values};
    writer.latest=d;writer.unsaved=true;
    const expiresIn=Math.max(0,d.expires-Date.now())+10;
    if(!persistent){
      try{
        if(hasInput)writeTab(sessionStorage,writer.tab,d);
        else sessionStorage.removeItem(writer.tab);
        writer.unsaved=false;
        note(hasInput?"입력값 임시 저장됨 · 이 탭에서 2시간":"이 탭에 입력값만 2시간 보관합니다. 온편집 수정은 사본으로 저장하세요.");
      }catch{note(tabError);}
      const id=window.setTimeout(()=>{
        try{read(writer.tab);}catch{/* Storage disabled. */}
        if(hasInput){writer.unsaved=true;note("초안 보관 시간이 지났습니다. 다시 입력하면 저장합니다.");}
      },expiresIn);
      return ()=>window.clearTimeout(id);
    }
    let active=true;
    note("이 PC에 암호화 저장 중…");
    writer.queue=writer.queue.then(async()=>{
      if(writer.latest!==d)return;
      if(hasInput&&!unchanged){
        writer.key??=await draftKey(link,writer.scope);
        const result=await persist(writer.scope,writer.key,d,writer.slot);
        writer.slot=result.slot;
        writer.fork ||= result.fork;
      }else if(!hasInput&&writer.slot){
        await remove(writer.slot);
        writer.slot=undefined;
      }
      if(!writer.preserveTab)try{sessionStorage.removeItem(writer.tab);}catch{/* No tab copy. */}
      if(!active||writer.closed)return;
      writer.unsaved=false;
      note(hasInput?"이 PC에 암호화 저장됨 · 마지막 입력 후 2시간":"입력하면 이 PC에 2시간 암호화 저장합니다.");
      if(writer.fork)warn("다른 탭의 변경과 별도로 저장했습니다. 다시 열 때 초안을 선택하세요.");
    }).catch(()=>{if(active)note(saveError);});
    const id=window.setTimeout(()=>{
      if(!active||writer.closed||!hasInput)return;
      note("초안 보관 시간이 지났습니다. 다시 입력하면 저장합니다.");
      writer.unsaved=true;
      const slot=writer.slot;
      writer.slot=undefined;
      if(slot)void remove(slot).catch(()=>{});
    },expiresIn);
    return ()=>{active=false;window.clearTimeout(id);};
  },[writer,persistent,link,values,previous,sent,blocked,checking]);

  useEffect(()=>{
    if(!writer)return;
    function pending(e:BeforeUnloadEvent){
      if(writer?.unsaved&&!writer.closed){e.preventDefault();e.returnValue=true;}
    }
    window.addEventListener("beforeunload",pending);
    return ()=>window.removeEventListener("beforeunload",pending);
  },[writer]);
  async function canLeave(){
    if(!writer)return true;
    await writer.queue;
    if(!writer.unsaved)return true;
    return decide("최신 입력값이 저장되지 않았습니다.","닫으면 최근 입력을 잃을 수 있습니다. 계속 작성하려면 취소하고 사본을 내려받으세요.","저장하지 않고 닫기");
  }
  async function clearActive(){
    if(!writer||!link||previous||checking||blocked||busy)return false;
    wait(true);
    try{
      await writer.queue;
      if(!writer.preserveTab){
        const tab=read(writer.tab);
        if(tab?.version===link.version)sessionStorage.removeItem(writer.tab);
      }
      // remove() compares revision as well as id. Never delete a newer tab's work.
      if(writer.slot)await remove(writer.slot);
      writer.closed=true;
      writers.delete(link);
      return true;
    }catch{
      warn("이 기기의 임시저장본을 지우지 못했습니다. 입력은 유지됩니다. 브라우저 저장 권한을 확인하세요.");
      return false;
    }finally{wait(false);}
  }
  async function toggle(){
    if(!writer||!link||busy)return;
    wait(true);
    try{
      if(persistent){
        if(!await decide("이 PC 저장을 끌까요?",
          "이 초안의 암호화 사본을 삭제하고 현재 입력값은 이 탭에서만 유지합니다."+
          (writer.preserveTab?" 이 탭에 남겨둔 다른 입력값은 지금 내용으로 교체됩니다.":""),"저장 끄기"))return;
        await writer.queue;
        if(Object.values(values).some(v=>v.trim())){
          try{writeTab(sessionStorage,writer.tab,{expires:Date.now()+ttl,version:link.version,values});}
          catch{warn("탭에 저장하지 못해 이 PC 저장을 유지했습니다. 기존 암호화 초안은 삭제하지 않았습니다.");return;}
        }
        const kept=writer.slot&&!await remove(writer.slot);
        writer.slot=undefined;writer.fork=false;writer.preserveTab=false;
        warn(kept?"다른 탭에서 수정한 초안은 유지했습니다.":"");enable(false);
      }else if(await decide("탭을 닫아도 이어쓸까요?",
        "공용 PC에서는 켜지 마세요. 비회원은 같은 브라우저에서 같은 작성 링크와 입장 암호를 가진 다른 사람도 초안을 열 수 있습니다. 입력한 항목만 이 브라우저에 암호화해 마지막 입력부터 2시간 보관합니다. 원본 파일과 온편집 수정은 포함되지 않습니다. 제출하거나 저장을 끄면 해당 초안을 삭제합니다.","암호화 저장 켜기")){
        const denial=await draftAccessIssue(link);
        if(denial){warn(denial);return;}
        warn("");enable(true);
      }
    }catch{warn("저장 설정을 변경하지 못했습니다. 이 브라우저의 사이트 데이터 저장 권한을 확인하세요.");}
    finally{wait(false);}
  }
  async function resume(apply:()=>void,exportOnly=false){
    if(!writer||!link||!previous||busy)return;
    wait(true);
    try{
      const denial=await draftAccessIssue(link);
      if(denial){offer([]);block(denial);return;}
      const latest=previous.slot?writer.key&&await currentRevision(previous.slot,writer.key):
        JSON.stringify(read(writer.tab))===JSON.stringify(previous);
      if(!latest||!valid(previous)){offer([]);check(true);refresh(true);reload(n=>n+1);return;}
    }catch{warn("초안의 최신 상태를 확인하지 못했습니다. 다시 시도하세요.");return;}
    finally{wait(false);}
    if(exportOnly){apply();return;}
    refresh(false);
    writer.preserveTab=!!previous.slot&&choices.some(c=>!c.slot);
    writer.slot=previous.slot;writer.restored=previous;
    apply();enable(!!previous.slot);offer([]);
  }
  async function discard(){
    if(!writer||!previous||busy)return;
    wait(true);
    try{
      if(!await decide("이전 입력값을 지울까요?","선택한 초안만 삭제합니다. 이미 제출한 문서는 유지됩니다.","초안 삭제"))return;
      if(previous.slot){
        if(!await remove(previous.slot)){reload(n=>n+1);return;}
      }else sessionStorage.removeItem(writer.tab);
      offer(current=>current.filter(c=>c!==previous));
    }catch{warn("초안을 삭제하지 못했습니다. 다시 시도하세요.");}
    finally{wait(false);}
  }
  return {previous,message,warning:warning||(changed?"다른 탭에서 바뀌었거나 보관이 끝난 초안입니다. 목록을 새로 확인했습니다.":""),canLeave,busy,checking,blocked,offline:accessIssue,persistent,ready:!!writer,choices,
    toggle,discard,resume,clearActive,retry:()=>reload(n=>n+1),
    select:(c:Choice)=>select(c.slot?.id??"tab")};
}
