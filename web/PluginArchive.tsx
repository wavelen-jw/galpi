import {localTime} from "./versionLabel";
import {useState} from "react";
import {Modal} from "./ui";
import type {Draft,PreviousDraft} from "./pluginDraft";

// Never copy internal handles, account metadata or a service principal to the file.
export function downloadWork({draft,version}:Pick<PreviousDraft,"draft"|"version">){
  const {updated,fields,state,excerpt}=draft;
  const text=JSON.stringify({version,updated,fields,state,excerpt},null,2);
  const link=document.createElement("a");
  link.href=URL.createObjectURL(new Blob([text],{type:"application/json;charset=utf-8"}));
  link.download="모두의 행정AI-임시작업-v"+version+"-"+updated+".json";
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),30000);
}

function label(key:string){
  const [,type,name]=key.split(":");
  try{return type==="position"?"입력란 "+(Number(name)+1):decodeURIComponent(name);}
  catch{return key;}
}

export function WorkContents({draft}:{draft:Draft}){
  const {state,fields,excerpt}=draft;
  return <>
      {excerpt&&<label className="pl-field">보관한 문안<textarea readOnly rows={4} value={excerpt}/></label>}
      {Object.keys(fields).length>0&&<label className="pl-field">미완성 입력
        <textarea readOnly rows={3} value={Object.entries(fields).map(([key,v])=>label(key)+"　"+String(v)).join("\n")}/>
      </label>}
      {state&&<label className="pl-field">작업 결과 원본<textarea rows={8} readOnly value={JSON.stringify(state,null,2)}/></label>}
  </>;
}

export function PluginArchive({items,selected,choose,canRestore,close,download,remove,busy}:{
  items:PreviousDraft[];selected:PreviousDraft;choose:(item:PreviousDraft)=>void;
  canRestore:boolean;close:()=>void;download:()=>void;remove:()=>void;busy:boolean;
}){
  const [deleting,confirm]=useState(false);
  return <Modal title="이전 작업 보기" variant="plugin-archive" close={close}>
    <div className="panel-body pl-stack">
      <label className="pl-field">저장 버전
        <select value={selected.version} disabled={busy||deleting} onChange={e=>{
          const choice=items.find(it=>it.version===Number(e.target.value));
          if(choice)choose(choice);
        }}>
          {items.map(({version,draft})=><option key={version} value={version}>v{version} · {localTime(draft.updated)}</option>)}
        </select>
      </label>
      <p>이 탭에 보관한 원본입니다. 이 화면을 열거나 내려받아도 앱으로 내용이 전달되지 않습니다.</p>
      <WorkContents draft={selected.draft}/>
      <small>{canRestore?"선택한 버전을 복원하려면 창을 닫고 이전 작업 복원을 누르세요.":"현재 버전의 작업은 그대로 유지됩니다."} 내려받은 파일은 본인이 안전하게 보관하세요.</small>
      {deleting?<><p>이 탭에서 v{selected.version} 저장본을 삭제할까요? 다른 버전과 개인 저장 데이터는 유지됩니다.</p>
        <div className="plugin-actions">
          <button className="secondary" onClick={()=>confirm(false)}>취소</button>
          <button className="primary" onClick={remove}>삭제 확인</button>
        </div></>:<div className="plugin-actions">
          <button className="secondary" disabled={busy} onClick={()=>confirm(true)}>이 저장본 삭제</button>
          <button className="primary" disabled={busy} onClick={download}>저장본 내려받기</button>
        </div>}
    </div>
  </Modal>;
}
