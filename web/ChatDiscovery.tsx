import {noticeExcerpt} from "./attachmentNotice";
import {localTime} from "./versionLabel";
import {useState,type ReactNode} from "react";
import {Icon,Popover} from "./ui";
import {quickStarts} from "./quickStart";
import type {Chat} from "./chatTypes";
import "./discovery.css";

export function SearchScope({label,writing,automatic,disabled,count,sources,chatOnly,toggleChat,webFirst,toggleWeb,children}:{
  label:string;writing?():void;automatic:boolean;disabled:boolean;count:number;sources?():void;children:ReactNode;
  chatOnly?:boolean;toggleChat():void;webFirst?:boolean;toggleWeb():void;
}) {
  const [anchor,setAnchor]=useState<HTMLButtonElement|null>(null);
  const value=label+(!automatic&&!chatOnly?" · 업무공간 자동 검색 꺼짐":"")+(count?" · 자료 "+count+"건":"");
  return <div className="composer-scope">
    <button className="scope-trigger" aria-expanded={!!anchor} disabled={disabled} title={(writing?"작성법 자동 · ":"")+"AI 검색 범위 · "+value}
      onClick={e=>setAnchor(anchor?null:e.currentTarget)}>
      <Icon name="search" size={16}/>{writing?"작성·검색 옵션":"AI 검색 범위"} <strong>{value}</strong><Icon name="down" size={14}/>
    </button>
    {anchor&&<Popover anchor={anchor} close={()=>setAnchor(null)} label="AI 검색 범위" variant="scope-menu" align="end">
      {writing&&<><button aria-label="작성 스킬" onClick={writing}><Icon name="book" size={17}/><span>작성법 · 자동<small>보고서, 보도자료 등 작성 스킬 선택</small></span><Icon name="right" size={16}/></button><hr/></>}
      <div className="scope-workspace">
        <b><Icon name="folder" size={17}/>업무공간</b>
        {children}
      </div>
      {sources&&<button aria-label="외부 자료원 검색" onClick={sources}>
        <Icon name="plug"/><span>연결된 자료원<small>자동 검색 범위 설정과 직접 조회</small></span><Icon name="right" size={16}/>
      </button>}
      {(chatOnly!==undefined||webFirst!==undefined)&&<><hr/><div className="scope-caption">이번 질문에만 적용</div></>}
      {chatOnly!==undefined&&<button aria-label="이 대화만" aria-pressed={chatOnly} onClick={toggleChat}>
        <Icon name="chat"/><span>이 대화만<small>다른 대화와 업무공간, 외부 자료원 자동 검색 제외</small></span>
        {chatOnly&&<Icon name="check" size={16}/>}</button>}
      {webFirst!==undefined&&<button aria-label="웹 검색 우선" aria-pressed={webFirst} onClick={toggleWeb}>
        <Icon name="globe"/><span>웹 검색 우선<small>공개 웹 자료를 먼저 검색</small></span>
        {webFirst&&<Icon name="check" size={16}/>}</button>}
    </Popover>}
  </div>;
}

export function QuickStart({report,open,join,collections,disabled,draft,hasForm}:{
  report?:()=>void;open?:()=>void;join?:()=>void;collections?:()=>void;disabled:boolean
  draft:boolean;hasForm:boolean
}) {
  if(draft){
    if(!collections||!hasForm)return null;
    const hint="첨부한 서식으로 시작";
    return <button className="quick-collection" disabled={disabled} onClick={collections}
      aria-label="기관 자료 취합" aria-description={hint}>
      <Icon name="report" size={16}/>기관 자료 취합<small>{hint}</small><Icon name="right" size={14}/>
    </button>;
  }
  const actions={editor:open,report,coauthor:join,collection:collections};
  return <nav className="quick-start" aria-label="빠른 시작">
    <div className="quick-actions">
      {quickStarts.map(({id,icon,label,description})=>actions[id]&&
        <button key={label} disabled={disabled} aria-label={id==="coauthor"||id==="collection"?label+" 시작":undefined} onClick={actions[id]} aria-description={description}>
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
