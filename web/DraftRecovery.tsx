import {useEffect,useState} from "react";
import type {Doc} from "./chatTypes";
import type {Control} from "./documents";
import type {DeskItem,Editor,StaleDraft} from "./onedit";
import {Modal,useAction} from "./ui";
import {onLibraryChanged} from "./libraryPages";

// Only request the selected edition and its current head, never the contents
// or the whole version history. A rename must not change which series we open.
export async function savedHead(read:Control["read"],source:string){
  const rows=await read("/account/library/lookup","POST",{ids:[source],heads:true}) as Doc[];
  const base=rows.find(f=>f.id===source);
  return base && rows.find(f=>f.id===base.newest && !f.archived);
}

export function useNewEdition(d:Control,e:Editor,active:boolean) {
  const [result,show]=useState<{source:string;file:Doc}>();
  const source=active && e.versionBase && d.importLocal && e.connected ? e.source : undefined;
  const check=useAction((id:string)=>savedHead(d.read,id));
  useEffect(()=>{
    show(undefined);
    if(!source)return;
    let timer:number|undefined,request=0;
    const refresh=()=>{
      if(document.hidden)return;
      window.clearTimeout(timer);
      const seq=++request;
      timer=window.setTimeout(async()=>{
        if(e.closed || e.source!==source || document.hidden)return;
        try {
          const file=await check(source);
          if(request!==seq || e.closed || e.source!==source)return;
          if(file && file.id!==source){
            if(e.unchanged)e.clearSavedMatch();
            show({source,file});
          }else show(undefined);
        }catch{
          // A failed background read cannot establish a new version. Save
          // and checkpoint still perform their own server-side checks.
        }
      },150);
    };
    const unsubscribe=onLibraryChanged(refresh);
    refresh();
    window.addEventListener("focus",refresh);
    window.addEventListener("pageshow",refresh);
    document.addEventListener("visibilitychange",refresh);
    return ()=>{
      request++;
      unsubscribe();
      window.clearTimeout(timer);
      window.removeEventListener("focus",refresh);
      window.removeEventListener("pageshow",refresh);
      document.removeEventListener("visibilitychange",refresh);
    };
  },[source,e,check]);
  return result && result.source===source ? result.file : undefined;
}

export function RecoveryDetails({slot}:{slot:string}){
  const [copy,setCopy]=useState("");
  const id=slot.slice(-12);
  return <details className="recovery-details">
    <summary>복구 정보</summary>
    <span>복구 번호 <code>{id}</code> </span>
    <button className="team-link" type="button" onClick={async()=>{
      try {await navigator.clipboard.writeText(id);setCopy("복사했습니다.");}
      catch{setCopy("복구 번호를 선택해 복사하세요.");}
    }}>번호 복사</button> <small role="status">{copy}</small>
  </details>;
}

export function StaleRecovery({d,e,stale}:{d:Control;e:Editor;stale:StaleDraft}){
  const [options,setOptions]=useState<{file?:Doc;draft?:DeskItem;unavailable:boolean}>();
  const [refresh,setRefresh]=useState(0);
  const [opening,setOpening]=useState(false);
  const [notice,setNotice]=useState("");
  const lookup=useAction(async()=>{
    const source=stale.source;
    const [head,desk]=await Promise.allSettled([
      source?savedHead(d.read,source):Promise.resolve(undefined),
      d.read("/onedit/resume-list","POST",{chat:e.chat}) as Promise<DeskItem[]>,
    ]);
    const file=head.status==="fulfilled"?head.value:undefined;
    const draft=desk.status==="fulfilled"?desk.value.find(item=>item.slot===stale.slot && item.version &&
      (item.version!==stale.version || stale.expired) && (!item.base || item.base===file?.id)):undefined;
    return {file,draft,unavailable:head.status==="rejected" || desk.status==="rejected"};
  });
  useEffect(()=>{
    let active=true;
    setOptions(undefined);
    void lookup().then(result=>{if(active)setOptions(result);});
    return ()=>{active=false;};
  },[stale,refresh,lookup]);
  const close=()=>{if(!e.working)void d.cancelRestore();};
  const {file,draft,unavailable}=options??{};
  async function openLatest(){
    if(!file || opening)return;
    setOpening(true);
    setNotice("");
    try{
      await d.openNewest(file);
      if(!e.closed && e.staleDraft===stale){
        setNotice("최신본을 열지 못했습니다. 저장 상태를 다시 확인한 후 선택하세요.");
        setRefresh(n=>n+1);
      }
    }finally{setOpening(false);}
  }
  return <Modal title="임시본 복원 불가" close={close} variant="doc-review">
    <div className="panel-body">
      <p role="alert">{stale.expired?"복원 확인 시간이 지났습니다.":draft?"다른 창에서 임시본을 갱신했습니다.":
        file && file.id!==stale.source?"다른 창에서 새 버전을 저장해 이 임시본을 더 이상 복원할 수 없습니다.":
          "임시본이나 저장 위치가 변경되어 이전 요청으로 복원할 수 없습니다."}</p>
      {notice&&<p role="alert">{notice}</p>}
      {!options?<p role="status">남아 있는 임시본과 저장본을 확인하고 있습니다.</p>:<>
        {file&&<p className="open-name">{file.name} · 최신 저장본 v{file.version}</p>}
        {draft&&<p>임시본을 다시 확인하고 복원하면 사본으로 저장하거나 내려받을 수 있습니다.</p>}
        {unavailable?<button className="secondary" onClick={()=>setRefresh(n=>n+1)}>저장 상태 다시 확인</button>:
          !file&&!draft&&<p>열 수 있는 저장본을 찾지 못했습니다. 업무공간에서 문서와 접근 권한을 확인하세요.</p>}
      </>}
    </div>
    <div className="doc-foot">
      <button className="secondary" onClick={close} disabled={e.working}>취소</button>
      {file&&<button className={draft?"secondary":"primary"} disabled={e.working||opening} onClick={()=>void openLatest()}>최신본 열기</button>}
      {draft&&<button className="primary" disabled={e.working||opening} onClick={()=>void d.resume(draft)}>임시본 다시 확인</button>}
    </div>
  </Modal>;
}
