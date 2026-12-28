import {localTime} from "./versionLabel";
import {useEffect,useState} from "react";
import {Modal} from "./ui";
import {downloadWork,WorkContents} from "./PluginArchive";
import {workRequest,type AccountCopy,type WorkRecord} from "./pluginAccount";
import {privateData, type Draft} from "./pluginDraft";

const message=(e:unknown)=>e instanceof Error?e.message:"저장 작업을 확인하지 못했습니다.";
const stamp=(n:number)=>localTime(n);

export function SaveWorkDialog({account,run,draft,suggestion,done,close}:{
  account:string;run:string;draft:Draft;suggestion?:string;done:(item:WorkRecord)=>void;close:()=>void;
}){
  const [title,name]=useState(suggestion??"");
  const [busy,wait]=useState(false);
  const [error,fail]=useState("");
  async function create(){
    if(busy||!title.trim())return;
    wait(true);fail("");
    const {fields,state,excerpt,updated}=draft;
    try{
      const {item}=await workRequest<{item:WorkRecord}>(account,{method:"save",run,title:title.trim(),revision:"",
        draft:{fields,state,excerpt,updated}},AbortSignal.timeout(12000));
      done(item);
    }catch(e){fail(message(e));}finally{wait(false);}
  }
  return <Modal title={suggestion?"다른 이름으로 저장":"작업 저장"} variant="plugin-archive" close={()=>{if(!busy)close();}}>
    <div className="panel-body pl-stack">
      <label className="pl-field">작업 이름
        <input value={title} data-initial-focus maxLength={80} placeholder="예) 2026년 예산" disabled={busy}
          onChange={e=>name(e.target.value)} onFocus={e=>e.target.select()}/>
      </label>
      <p>내 계정에 새 작업으로 저장하고 이번 실행에서 이후 변경도 자동 저장합니다. 공유가 끝나도 내 저장 데이터에서 확인할 수 있습니다.</p>
      <details><summary>저장할 내용 확인</summary><WorkContents draft={draft}/></details>
      <small>비밀번호·인증정보·민감한 원문이 없는지 확인하세요.</small>
      {error&&<div role="alert">{error}</div>}
      <div className="plugin-actions">
        <button className="secondary" disabled={busy} onClick={close}>취소</button>
        <button className="primary" disabled={busy||!title.trim()} onClick={()=>void create()}>저장하고 자동 저장 켜기</button>
      </div>
    </div>
  </Modal>;
}

type Props={
  account:string;close:()=>void;changed?:()=>void;
  run?:string;version?:number;locked?:boolean;
  manage?:(before:WorkRecord,after?:WorkRecord)=>void;
  restore?:(copy:AccountCopy)=>void;
};
export function AccountWorkDialog({account,close,run,version,restore,locked,changed,manage}:Props){
  const [capacity,measure]=useState<{usage:Record<string,number>;limit:number}>();
  const [items,list]=useState<WorkRecord[]>();
  const [picked,pick]=useState("");
  const [approved,confirm]=useState("");
  const [copy,setCopy]=useState<AccountCopy>();
  const [mode,edit]=useState<"delete"|"rename">();
  const [title,name]=useState("");
  const [busy,wait]=useState(false);
  const [error,fail]=useState("");
  const [notice,say]=useState("");
  const item=items?.find(it=>it.key===picked)??items?.[0];
  const disconnected=!!run&&!!item&&!item.connected;
  const approvedRead=!disconnected||approved===item?.key;
  const current=copy&&item&&copy.item.key===item.key&&copy.item.revision===item.revision?copy:undefined;
  useEffect(()=>{
    const controller=new AbortController();
    workRequest<{items:WorkRecord[];usage:Record<string,number>;limit:number}>(account,{method:"list",run},controller.signal)
      .then(data=>{if(!controller.signal.aborted){list(data.items);measure(data);}}).catch(e=>{if(!controller.signal.aborted)fail(message(e));});
    return ()=>controller.abort();
  },[account,run]);
  useEffect(()=>{
    if(!item||!approvedRead)return;
    const controller=new AbortController();
    const {key,revision}=item;
    workRequest<AccountCopy>(account,{method:"read",run,key,revision,...(disconnected?{confirm:true}:{})},controller.signal)
      .then(data=>{if(!controller.signal.aborted)setCopy(data);})
      .catch(e=>{if(!controller.signal.aborted)fail(message(e));});
    return ()=>controller.abort();
  },[account,run,item,approvedRead,disconnected]);
  async function apply(row:WorkRecord){
    if(!mode||busy)return;
    wait(true);fail("");say("");
    try{
      const target={key:row.key,revision:row.revision};
      if(mode==="delete"){
        await workRequest(account,{method:"delete",...target,confirm:true});
        measure(undefined);list(items?.filter(it=>it.key!==row.key));setCopy(undefined);pick("");confirm("");
        manage?.(row);say("이 작업을 삭제했습니다.");
      }else{
        const {item:updated}=await workRequest<{item:WorkRecord}>(account,{method:"rename",...target,title:title.trim()});
        list(items?.map(it=>it.key===row.key?updated:it));manage?.(row,updated);
        say("이름을 변경했습니다.");
      }
      edit(undefined);changed?.();
    }catch(e){fail(message(e));}finally{wait(false);}
  }

  return <Modal title={run?"이어서 작업":"저장한 작업"} variant="plugin-archive" close={()=>{if(!busy)close();}}>
    <div className="panel-body pl-stack">
      {item?<>
        <label className="pl-field">저장 작업 선택
          <select disabled={busy||!!mode} value={item.key} onChange={e=>{
            if(item.key===e.target.value)return;
            pick(e.target.value);fail("");say("");setCopy(undefined);confirm("");
          }}>
            {items?.map(row=><option key={row.key} value={row.key}>{row.title} · {run?"":row.name+" · "}v{row.version} · {stamp(row.updated)}{row.connected?"":" · 별도 보관"}</option>)}
          </select>
        </label>
        {capacity&&<small className="work-info">이 앱의 전체 작업 · 사용 {Math.ceil(capacity.usage[item.id]/1024)} KiB / {capacity.limit/1024} KiB · 남음 {Math.floor((capacity.limit-capacity.usage[item.id])/1024)} KiB</small>}
        <small className="work-info">{item.name} · v{item.version} · {item.connected?"현재 설치":"별도 보관"} · {stamp(item.updated)}</small>
        {!approvedRead&&<>
          <p>이전 설치에서 보관한 작업입니다. 내용을 확인해도 새 앱에는 전달되지 않습니다.</p>
          <button className="secondary" onClick={()=>confirm(item.key)}>이전 설치 작업 확인</button>
        </>}
        {current&&<>
          {mode?<>
            {mode==="delete"?<p>‘{item.title}’ 작업을 계정에서 삭제할까요? 다른 작업과 이 탭의 임시저장은 유지됩니다.</p>:
              <label className="pl-field">새 작업 이름<input maxLength={80} disabled={busy} value={title} onChange={e=>name(e.target.value)}/></label>}
            <div className="plugin-actions">
              <button className="secondary" disabled={busy} onClick={()=>edit(undefined)}>취소</button>
              <button className="primary" disabled={busy||(mode==="rename"&&!title.trim())} onClick={()=>void apply(item)}>
                {mode==="delete"?"삭제 확인":"변경 확인"}</button>
            </div>
          </>:<>
            {run?<p>{locked?"이 탭의 작업을 먼저 저장하세요. 저장한 뒤 다른 작업을 열 수 있습니다.":
              item.connected&&item.version===version?"열면 결과와 입력을 앱에 전달하고 이 작업에 변경을 자동 저장합니다.":
              "이전 설치나 다른 판본의 원본은 유지됩니다. 열어서 수정한 뒤 새 이름으로 저장하세요."}</p>:
              <small>앱 실행 권한과 별도로 보관하는 내 작업입니다. 복원하려면 앱에서 이어서 작업을 선택하세요.</small>}
            {privateData(current.draft)&&<p role="alert">개인정보·인증정보 의심 항목이 있습니다. 기존 저장본을 확인하고 필요하면 삭제하세요. 앱으로 복원할 수 없습니다.</p>}
            {restore&&<button className="primary" disabled={locked||privateData(current.draft)} onClick={()=>restore(current)}>이 작업 열기</button>}
            <WorkContents draft={current.draft}/>
            <div className="plugin-actions">
              <button className="secondary" onClick={()=>{name(item.title);edit("rename");}}>이름 변경</button>
              <button className="secondary" onClick={()=>edit("delete")}>작업 삭제</button>
              <button className="secondary" onClick={()=>downloadWork({version:item.version,draft:current.draft})}>저장본 내려받기</button>
            </div>
          </>}
        </>}
      </>:items?<p>저장한 작업이 없습니다.{run&&" 앱을 사용한 뒤 저장을 선택하세요."}</p>:!error&&<span>확인 중…</span>}
      {error&&<div role="alert">{error}</div>}
      {notice&&<div role="status">{notice}</div>}
    </div>
  </Modal>;
}
