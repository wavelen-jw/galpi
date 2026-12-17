import { useState } from "react";
import type { Chat, Doc } from "./chatTypes";
import { hosted, type Model } from "./site";

type Save = (path:string, method:string, body?:unknown) => void;
export type Space = {name:string; discoverable:boolean};
export type Decision = {
  id:string; scope:string; source:string; side:"question"|"answer"|"manual"; updated:number;
  kind:"decision";body:string;confirmed:number;unavailable:number;original_time?:number;
  action:string; quote:string; reason:string; proposal?:string; applied?:string;
  previous?:string; active:number; withdrawn?:number; ended?:number; reusable?:number;
};

export function ChatScope({chat,save,disabled}:{chat:Chat;save:Save;disabled:boolean}) {
  const old=chat.turns.at(-1)?.workspace??"";
  const [name,setName]=useState(old);
  const update=(workspace:string)=>{
    if(window.confirm("대화의 업무 범위를 바꿀까요? 기존 문답은 보관됩니다. 접근 범위를 다시 확인하기 위해 이전 답변의 자동 전달 및 기존 인용이 초기화됩니다."))
      save("/chats/"+chat.id+"/workspace","PUT",{workspace,previous:old,head:chat.head});
  };
  return <details className="work-detail">
    <summary>현재 업무 범위 · {old||"기본 자료함"}</summary>
    <div className="work-controls">
      <label>대화 연결<input list="work-spaces" disabled={disabled} value={name} onChange={e=>setName(e.target.value)}/></label>
      <div className="data-actions">
        <button disabled={disabled||!name.trim()||name.trim()===old} onClick={()=>update(name)}>연결 변경</button>
        {!!old&&<button disabled={disabled} onClick={()=>update("")}>연결 해제</button>}
      </div>
      <small>내 자료에서 첨부와 저장본의 업무 범위를 먼저 맞춰 주세요. 분기나 기억이 있는 대화는 이동할 수 없습니다. 편집 중에는 먼저 저장하고 닫아 주세요.</small>
    </div>
  </details>;
}

export function FileScope({doc,disabled,save}:{doc:Doc;disabled:boolean;save:Save}) {
  const old=doc.workspace === undefined?"":doc.workspace;
  const [value,setValue]=useState(old??"");
  const move=(workspace:string)=>save("/files/"+doc.id+"/workspace","PUT",{workspace,previous:old});
  return <details className="work-detail">
    <summary>업무 연결 · {old===null?"원래 첨부한 대화만":old || "기본 자료함"}</summary>
    <div className="work-controls">
      <label>이 판본의 업무 범위<input list="work-spaces" value={value} placeholder="기본 자료함"
        onChange={e=>setValue(e.target.value)} disabled={disabled}/></label>
      <div className="data-actions">
        <button disabled={disabled||!value.trim()||value.trim()===old} onClick={()=>move(value)}>연결 저장</button>
        {old!=="" && <button disabled={disabled} onClick={()=>move("")}>연결 해제</button>}
      </div>
      <small>해제하면 기본 자료함으로 돌아갑니다. 전송 권한은 그대로입니다. 연결 변경 시 이미 보낸 자료의 이전 답변과 인용은 다시 불러오지 않습니다.</small>
    </div>
  </details>;
}

export function Discovery({spaces,save,disabled}:{spaces:Space[];save:Save;disabled:boolean}) {
  return <><datalist id="work-spaces">{spaces.map(s=><option key={s.name} value={s.name}/>)}</datalist>
    {!!spaces.length && <details className="work-detail">
      <summary>기본 대화에서 검색할 업무 · {spaces.filter(s=>s.discoverable).length}개 허용</summary>
      <p>업무 범위를 비워 둔 대화에서도 선택한 업무의 허용 자료·이전 대화·확인한 결정을 찾을 수 있습니다. 같은 자료함에서 개인화를 켰을 때만 사용합니다.</p>
      {spaces.map(s=><label key={s.name}><input type="checkbox" checked={s.discoverable} disabled={disabled}
        onChange={e=>save("/workspaces/discovery","PUT",{workspace:s.name,enabled:e.target.checked})}/>{s.name}</label>)}
    </details>}
  </>;
}

const actionLabels:Record<string,string>={adopt:"채택",exclude:"제외",correct:"정정",restore:"재포함"};
const stamp=(n:number)=>new Date(n*1000).toLocaleString("ko-KR",{dateStyle:"short",timeStyle:"short"});
export function Decisions({chat,items,docs,save,home,enabled,disabled,origin,account}:{
  chat:Chat|null;items:Decision[];docs:Doc[];save:Save;home?:Model;enabled:boolean;disabled:boolean;origin:(tid:string)=>void;account:boolean
}) {
  const [edit,setEdit]=useState<Pick<Decision,"id"|"action"|"quote"|"reason"> | null>(null);
  const turns=chat?.turns.filter(t=>t.status==="completed"&&(!hosted||!home||t.model===home))??[];
  if(!items.length)return null;
  const usable=(d:Decision)=>!!(enabled && d.active && !d.unavailable && (!d.applied ||
      docs.some(v=>v.id===d.applied && v.approved && v.workspace===d.scope)));
  return <details className="work-detail work-history">
    <summary>업무 결정 · {items.length}건 기록 · {items.filter(usable).length}건 검색 가능</summary>
    {!!items.length&&<div className="decision-list">
    {items.map(d=>{
      const version=docs.find(v=>v.id===d.applied);
      const previous=items.find(r=>r.id===d.previous);
      return <div className="data-row" key={d.id}>
        <b>{d.scope || (d.reusable?"기본 대화":"해당 대화")} · {actionLabels[d.action]}</b>
        <small> {stamp(d.updated)} · {d.active?(usable(d)?"사용 중":"검색 보류"):d.withdrawn?"철회됨":"이전 결정"}</small>
        {d.active===1&&!usable(d)&&<small>원문·저장본의 권한 또는 개인화 설정을 확인해 주세요.</small>}
        <p>{d.side==="answer"?"답변 중 직접 확인":d.side==="manual"?"직접 정정":"내 요청"} · {d.quote}</p>
        {d.original_time&&<small>원문 · {stamp(d.original_time)}</small>}
        {d.proposal&&<small>연결한 제안 · {turns.find(t=>t.id===d.proposal)?.answer.slice(0,100) || "별도 원문 참조"}</small>}
        {d.reason&&<p>이유 · {d.reason}</p>}
        {previous&&<small>이전 결정 · {previous.quote.slice(0,100)}</small>}
        {d.applied&&<small>반영 확인 · {version?version.name+" v"+version.version:"확인할 수 없는 판본"}</small>}
        {edit?.id===d.id && !!d.active && <form className="preference-form" onSubmit={e=>{
          e.preventDefault();
          if(disabled||!edit.quote.trim())return;
          save("/decisions/"+d.id,"PUT",{action:edit.action,quote:edit.quote,reason:edit.reason});
        }}>
          <label>적용 방식
            <select value={edit.action} onChange={e=>setEdit({...edit,action:e.target.value})}>
              <option value="adopt">채택</option><option value="exclude">제외</option>
            </select>
          </label>
          <label>정정할 결정
            <textarea required rows={3} maxLength={4000} value={edit.quote} onChange={e=>setEdit({...edit,quote:e.target.value})}/>
          </label>
          <label>이유 (선택)
            <textarea rows={2} maxLength={4000} value={edit.reason} onChange={e=>setEdit({...edit,reason:e.target.value})}/>
          </label>
          <small>이전 결정은 이력에 남습니다. 원래 대화와 저장한 문서는 바뀌지 않습니다.</small>
          <div className="organize-actions">
            <button type="button" className="secondary" disabled={disabled} onClick={()=>setEdit(null)}>취소</button>
            <button className="primary" disabled={disabled||!edit.quote.trim()}>정정 저장</button>
          </div>
        </form>}
        <div className="data-actions">
          {d.source && !d.unavailable && <button disabled={disabled} onClick={()=>origin(d.source)}>근거 대화</button>}
          {account && usable(d) && edit?.id!==d.id &&
            <button disabled={disabled} onClick={()=>setEdit({id:d.id,action:d.action==="exclude"?"exclude":"adopt",
              quote:d.quote,reason:d.reason})}>결정 정정</button>}
          {d.active===1 && <button disabled={disabled} onClick={()=>save("/decisions/"+d.id+"/withdraw","POST")}>결정 철회</button>}
          <button disabled={disabled} className="danger" onClick={()=>{
            if(window.confirm("관련 정정 이력까지 삭제할까요? 원래 대화는 남습니다."))save("/decisions/"+d.id,"DELETE");
          }}>결정 이력 삭제</button>
        </div>
      </div>;
    })}
    </div>}
  </details>;
}
