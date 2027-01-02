import {localTime} from "./versionLabel";
import { useState } from "react";
import type { Chat, Doc } from "./chatTypes";
import { hosted, type Model } from "./site";

type Save = (path:string, method:string, body?:unknown) => void;
export type Space = {parent?:string;shared?:boolean;name:string; title?:string; discoverable:boolean};
export function workspaceTitle(spaces:Space[]|undefined,name:string|null|undefined) {
  if (name===null) return "원래 대화만";
  return name ? spaces?.find(s=>s.name===name)?.title || name : "미분류";
}
function spacePath(spaces:Space[]) {
  const index=new Map(spaces.map(s=>[s.name,s]));
  return (space:Space)=>{
    const seen=new Set<string>(),titles:string[]=[];
    let item:Space|undefined=space;
    while(item&&!seen.has(item.name)){
      seen.add(item.name);titles.unshift(item.title||item.name);
      item=item.parent?index.get(item.parent):undefined;
    }
    return titles.join(" › ");
  };
}
export function WorkspaceOptions({spaces,defaultLabel="미분류"}:{spaces:Space[];defaultLabel?:string}) {
  const path=spacePath(spaces);
  return <><option value="">{defaultLabel}</option>{spaces.map(s=><option key={s.name} value={s.name}>{path(s)}</option>)}</>;
}
export type Decision = {
  id:string; scope:string; source:string; side:"question"|"answer"|"manual"; updated:number;
  kind:"decision";body:string;confirmed:number;unavailable:number;original_time?:number;
  action:string; quote:string; reason:string; proposal?:string; applied?:string;
  previous?:string; active:number; withdrawn?:number; ended?:number; reusable?:number;
};

export function ChatScope({spaces,current,disabled,automatic,locked,help,clear,toggle}:{
  spaces:Space[];current:string;disabled:boolean;automatic:boolean;locked:boolean;help:string;
  clear():void;toggle(name:string,enabled:boolean,descendants:string[]):void;
}) {
  const [include,setInclude]=useState(false);
  function descendants(root:string){
    const selected=new Set([root]);
    for(const name of selected)
      for(const child of spaces)if(child.parent===name)selected.add(child.name);
    selected.delete(root);
    return [...selected];
  }
  const path=spacePath(spaces);
  if(current)return <div className="scope-spaces">
    <label><span>{workspaceTitle(spaces,current)} 전용</span>
      <input type="checkbox" role="switch" checked disabled={disabled||locked} onChange={clear}/>
    </label>
    <small>{locked?"문서를 닫은 후 범위를 변경할 수 있습니다.":"전용 설정을 끄면 일반 대화의 검색 범위로 돌아갑니다."}</small>
  </div>;
  if(!automatic)return <small>{help}</small>;
  if(!spaces.length)return <small>내 업무공간에서 공간을 만들면 여기에 표시됩니다.</small>;
  return <div className="scope-spaces">
    <small>일반 대화 전체에 적용됩니다. {spaces.length}개 공간 중 여러 곳을 선택할 수 있습니다.</small>
    {spaces.some(s=>s.parent)&&<label><input type="checkbox" checked={include} disabled={disabled}
      onChange={e=>setInclude(e.currentTarget.checked)}/><span>하위 업무공간도 함께 켜고 끄기</span></label>}
    <div className="scope-list" role="group" aria-label="업무공간 선택">
      {spaces.map(space=><label key={space.name}>
        <span>{path(space)}</span>
        <input type="checkbox" role="switch" checked={space.discoverable} disabled={disabled}
          onChange={e=>toggle(space.name,e.currentTarget.checked,include?descendants(space.name):[])}/>
      </label>)}
    </div>
  </div>;
}

const actionLabels:Record<string,string>={adopt:"채택",exclude:"제외",correct:"정정",restore:"재포함"};
const stamp=(n:number)=>localTime(n*1000);
export function Decisions({chat,items,docs,spaces,save,home,enabled,disabled,origin,account}:{
  chat:Chat|null;items:Decision[];docs:Doc[];spaces?:Space[];save:Save;home?:Model;enabled:boolean;disabled:boolean;origin:(tid:string)=>void;account:boolean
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
        <b>{d.scope ? workspaceTitle(spaces,d.scope) : (d.reusable?"기본 대화":"해당 대화")} · {actionLabels[d.action]}</b>
        <small> {stamp(d.updated)} · {d.active?(usable(d)?"사용 중":"검색 보류"):d.withdrawn?"철회됨":"이전 결정"}</small>
        {d.active===1&&!usable(d)&&<small>원문·저장본의 권한 또는 개인화 설정을 확인해 주세요.</small>}
        <p>{d.side==="answer"?"답변 중 직접 확인":d.side==="manual"?"직접 정정":"내 요청"} · {d.quote}</p>
        {d.original_time&&<small>원문 · {stamp(d.original_time)}</small>}
        {d.proposal&&<small>연결한 제안 · {turns.find(t=>t.id===d.proposal)?.answer.slice(0,100) || "별도 원문 참조"}</small>}
        {d.reason&&<p>이유 · {d.reason}</p>}
        {previous&&<small>이전 결정 · {previous.quote.slice(0,100)}</small>}
        {d.applied&&<small>반영 확인 · {version?version.name+" v"+version.version:"확인할 수 없는 버전"}</small>}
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
