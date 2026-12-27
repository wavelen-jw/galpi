import {useEffect,useState} from "react";
import {Modal} from "./ui";
import {downloadWork,WorkContents} from "./PluginArchive";
import {workRequest,type AccountCopy,type WorkRecord} from "./pluginAccount";
import type {Draft} from "./pluginDraft";

type Props={
  account:string;close:()=>void;changed?:()=>void;
  run?:string;version?:number;
  save?:{draft:Draft;start:(revision:string)=>void};
  restore?:(copy:AccountCopy)=>void;
};
const message=(e:unknown)=>e instanceof Error?e.message:"저장 작업을 확인하지 못했습니다.";
const stamp=(n:number)=>new Date(n).toLocaleString("ko-KR");

export function AccountWorkDialog({account,close,run,version,save,restore,changed}:Props){
  const [items,list]=useState<WorkRecord[]>();
  const [picked,pick]=useState("");
  const [approved,confirm]=useState("");
  const [copy,setCopy]=useState<AccountCopy>();
  const [deleting,ask]=useState(false);
  const [replace,agree]=useState(false);
  const [busy,wait]=useState(false);
  const [error,fail]=useState("");
  const [notice,say]=useState("");
  const item=items?.find(it=>it.key===picked)??items?.[0];
  const target=items?.find(it=>it.version===version&&it.connected);
  const disconnected=!!run&&!!item&&!item.connected;
  const approvedRead=!disconnected||approved===item?.key;
  const current=copy&&item&&copy.item.key===item.key&&copy.item.revision===item.revision?copy:undefined;
  useEffect(()=>{
    const controller=new AbortController();
    workRequest<{items:WorkRecord[]}>(account,{method:"list",run},controller.signal)
      .then(data=>list(data.items)).catch(e=>{if(!controller.signal.aborted)fail(message(e));});
    return ()=>controller.abort();
  },[account,run]);
  useEffect(()=>{
    if(save||!item||!approvedRead)return;
    const controller=new AbortController();
    const {key,revision}=item;
    workRequest<AccountCopy>(account,{method:"read",run,key,revision,...(disconnected?{confirm:true}:{})},controller.signal)
      .then(data=>{if(!controller.signal.aborted)setCopy(data);})
      .catch(e=>{if(!controller.signal.aborted)fail(message(e));});
    return ()=>controller.abort();
  },[account,run,save,item,approvedRead,disconnected]);
  async function remove(row:WorkRecord){
    wait(true);fail("");
    try{
      await workRequest(account,{method:"delete",key:row.key,revision:row.revision,confirm:true});
      list(items?.filter(it=>it.key!==row.key));setCopy(undefined);pick("");
      say("계정에서 이 작업을 삭제했습니다.");changed?.();
    }catch(e){fail(message(e));}finally{ask(false);wait(false);}
  }

  return <Modal title={save?"계정에 저장":run?"계정 작업":"저장한 작업"} variant="plugin-archive" close={close}>
    <div className="panel-body pl-stack">
      {save?<>
        <p>이 내용을 내 계정에 저장하면 탭을 닫거나 로그아웃한 뒤에도 복원할 수 있습니다. 이번 실행에서 이후 변경도 자동 저장합니다.</p>
        <WorkContents draft={save.draft}/>
        <small>비밀번호·인증정보·민감한 원문이 없는지 확인하세요. 공유가 끝나도 본인이 삭제할 때까지 내 저장 데이터에 남습니다.</small>
        {target&&<label className="work-replace"><input type="checkbox" checked={replace} onChange={e=>agree(e.target.checked)}/>
          v{version}의 기존 계정 저장본({stamp(target.updated)})을 이 내용으로 교체합니다.</label>}
        <div className="plugin-actions">
          <button className="secondary" onClick={close}>취소</button>
          <button className="primary" disabled={!items||!!target&&!replace} onClick={()=>save.start(target?.revision??"")}>저장하고 자동 저장 켜기</button>
        </div>
      </>:item?<>
        <label className="pl-field">저장 작업 선택
          <select disabled={busy||deleting} value={item.key} onChange={e=>{
            pick(e.target.value);fail("");say("");setCopy(undefined);confirm("");
          }}>
            {items?.map(row=><option key={row.key} value={row.key}>{row.name} · v{row.version} · {stamp(row.updated)}{row.connected?"":" · 별도 보관"}</option>)}
          </select>
        </label>
        <small className="work-info">{item.name} · v{item.version} · {item.connected?"현재 설치":"별도 보관"} · {stamp(item.updated)}</small>
        {!approvedRead&&<>
          <p>이전 설치에서 보관한 작업입니다. 내용을 확인해도 새 앱에는 전달되지 않습니다.</p>
          <button className="secondary" onClick={()=>confirm(item.key)}>이전 설치 작업 확인</button>
        </>}
        {current&&<>
          <WorkContents draft={current.draft}/>
          {run?<small>{restore?
            "복원하면 작업 결과와 입력을 현재 앱에 전달합니다. "+
            (item.connected&&item.version===version?"이번 실행의 변경도 계정에 자동 저장합니다.":"원본은 유지됩니다. 새 판본이나 새 설치에서는 계정에 저장을 다시 선택하세요."):
            "현재 탭에 작업이 있습니다. 필요한 내용을 먼저 보관하고 이 탭의 임시저장을 삭제한 뒤 복원하세요."}</small>:
            <small>앱 실행 권한과 별도로 보관하는 내 작업입니다. 복원하려면 앱을 실행하고 계정 작업을 여세요.</small>}
          {deleting?<><p>이 계정 저장본을 삭제할까요? 다른 저장본과 앱에 저장한 값, 열린 탭의 임시저장은 유지됩니다.</p>
            <div className="plugin-actions">
              <button className="secondary" disabled={busy} onClick={()=>ask(false)}>취소</button>
              <button className="primary" disabled={busy} onClick={()=>void remove(item)}>삭제 확인</button>
            </div>
          </>:<div className="plugin-actions">
            {!run&&<button className="secondary" onClick={()=>ask(true)}>계정 작업 삭제</button>}
            <button className="secondary" onClick={()=>downloadWork({version:item.version,draft:current.draft})}>저장본 내려받기</button>
            {restore&&<button className="primary" onClick={()=>restore(current)}>이 작업 복원</button>}
          </div>}
        </>}
      </>:items?<p>계정에 저장한 작업이 없습니다.{run&&" 앱을 사용한 뒤 계정에 저장을 선택하세요."}</p>:!error&&<span>확인 중…</span>}
      {error&&<div role="alert">{error}</div>}
      {notice&&<div role="status">{notice}</div>}
    </div>
  </Modal>;
}
