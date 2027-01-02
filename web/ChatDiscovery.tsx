import {noticeExcerpt} from "./attachmentNotice";
import {localTime} from "./versionLabel";
import {useState,type ReactNode} from "react";
import {Icon,Popover,Modal} from "./ui";
import {quickStarts} from "./quickStart";
import type {Chat} from "./chatTypes";
import "./discovery.css";

import {SourceSwitches,type AutoSources} from "./AutoSources";

export function SearchScope({label,automatic,disabled,count,sources,children}:{
  label:string;automatic:boolean;disabled:boolean;count:number;sources?:AutoSources;children:ReactNode;
}) {
  const [anchor,setAnchor]=useState<HTMLButtonElement|null>(null);
  const [consent,ask]=useState<{settings:AutoSources["settings"];description:string;accept:()=>Promise<void>}>();
  const active=sources?.settings?.consent==="granted"?sources.enabled.filter(id=>!sources.selected||sources.selected.includes(id)).length:0;
  const value=label+(active?" · 외부 자료원 "+active+"개":"")+(!automatic?" · 업무공간 자동 검색 꺼짐":"")+(count?" · 자료 "+count+"건":"");
  return <div className="composer-scope">
    <button className="scope-trigger" aria-expanded={!!anchor} disabled={disabled} aria-label={"AI 검색 범위 · "+value} title={"AI 검색 범위 · "+value}
      onClick={e=>setAnchor(anchor?null:e.currentTarget)}>
      <Icon name="search" size={16}/><span>AI 검색 범위 </span><strong>{label==="기본"&&!active&&!count&&automatic?"기본":"선택"}</strong><Icon name="down" size={14}/>
    </button>
    {anchor&&<Popover anchor={anchor} close={()=>setAnchor(null)} label="AI 검색 범위" variant="scope-menu" align="end">
      <strong className="scope-heading">AI 검색 범위</strong>
      <div className="scope-workspace">
        <b><Icon name="folder" size={17}/>업무공간</b>
        {children}
      </div>
      {sources&&<details className="scope-connectors">
        <summary><Icon name="plug" size={17}/>외부 자료원<span>설정</span><Icon name="down" size={14}/></summary>
        <small>자동 검색 설정은 업무도구의 커넥터 설정과 함께 변경됩니다.</small>
        <SourceSwitches auto={sources} ask={item=>{setAnchor(null);ask({...item,settings:sources.settings});}}/>
      </details>}
    </Popover>}
    {consent&&sources?.settings===consent.settings&&<Modal title="AI 자동 검색을 허용할까요?" close={()=>ask(undefined)}>
      <div className="panel-body"><p>{consent.description}</p>
        <div className="organize-actions"><button className="secondary" onClick={()=>ask(undefined)}>취소</button>
        <button className="primary" disabled={disabled||sources?.saving} onClick={()=>{ask(undefined);void consent.accept();}}>허용</button></div>
      </div></Modal>}
  </div>;
}

export function QuickStart({report,collections,disabled,draft,hasForm}:{
  report?:(prompt:string)=>void;collections?:()=>void;disabled:boolean
  draft:boolean;hasForm:boolean
}) {
  if(draft){
    if(!collections||!hasForm)return null;
    const hint="첨부한 서식으로 시작";
    return <button className="quick-collection" disabled={disabled} onClick={collections}
      aria-label="기관 문서 취합" aria-description={hint}>
      <Icon name="report" size={16}/>기관 문서 취합<small>{hint}</small><Icon name="right" size={14}/>
    </button>;
  }
  if(!report)return null;
  return <nav className="quick-start" aria-label="빠른 시작">
    <div className="quick-actions">
      {quickStarts.map(({icon,label,prompt})=>
        <button key={label} disabled={disabled} onClick={()=>report(prompt)} aria-description="예시 질문을 입력합니다. 내용을 확인하고 전송하세요.">
          <Icon name={icon} size={17}/>{label}
        </button>)}
    </div>
  </nav>;
}

export const chatTime=(seconds:number)=>localTime(seconds*1000);

export function searchableChats(rows:Chat[], drafts:ReadonlyMap<string,string>):Chat[] {
  // Opening a document can allocate an empty chat. Keep actual unsent work discoverable.
  return rows.flatMap(row=>{
    if(row.head||row.preview||row.title!=="새 대화")return [row];
    const draft=drafts.get(row.id);
    return draft?[{...row,title:draft+" · 작성 중",match:undefined}]:[];
  });
}

export function SearchRow({row,open,disabled,space}:{row:Chat;space?:string;open:()=>void;disabled:boolean}) {
  const m=row.match, body=m&&m.kind!=="title";
  const date=body?m.created:row.updated;
  const show=(value:string)=>noticeExcerpt(value).replace(/\*\*|`/g,"").replace(/\[([^\]]+)\]\([^)]+\)/g,"$1");
  const snippet=m&&<>{show(m.before)}<mark>{show(m.hit)}</mark>{show(m.after)}</>;
  return <button disabled={disabled} className="chat-row search-row" onClick={open}>
    <Icon name="chat" size={17}/>
    <div className="search-content">
      <b>{body||!m?show(row.title):snippet}</b>
      {body?<div className="search-excerpt">{snippet}</div>:row.preview&&<div className="search-preview">{show(row.preview)}</div>}
      {space&&<span className="search-workspace" title={space}>{space}</span>}
      <small>{!m?"":body?m.kind==="question"?"내 질문 · ":"AI 답변 · ":"대화 제목 · "}
        {!!date&&chatTime(date)}</small>
    </div>
  </button>;
}
