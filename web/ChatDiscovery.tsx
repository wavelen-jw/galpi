import {useState} from "react";
import {Icon} from "./ui";
import type {Chat} from "./chatTypes";
import "./discovery.css";

export function QuickStart({account,upload,open,join,collections,disabled,draft,hasForm}:{
  account?:string;upload:()=>void;open?:()=>void;join?:()=>void;collections?:()=>void;disabled:boolean
  draft:boolean;hasForm:boolean
}) {
  const key="galpi:quick-start:" + account;
  const [hidden,hide]=useState(()=>{
    try{return !!account && localStorage.getItem(key)==="hidden";}catch{return false;}
  });
  function toggle(){
    hide(!hidden);
    if(account)try{if(hidden)localStorage.removeItem(key);else localStorage.setItem(key,"hidden");}catch{/* session only */}
  }
  if(draft){
    if(hidden||!collections)return null;
    const hint=hasForm?"첨부한 서식으로 시작":"보낸 메일이나 HWPX로 시작";
    return <button className="quick-collection" disabled={disabled} onClick={collections}
      aria-label="기관 자료 취합" aria-description={hint}>
      <Icon name="report" size={16}/>기관 자료 취합<small>{hint}</small><Icon name="right" size={14}/>
    </button>;
  }
  return <nav className="quick-start" aria-label="빠른 시작">
    {!hidden&&<div className="quick-actions">
      <button disabled={disabled} onClick={upload}><Icon name="clip"/>자료로 보고서 작성</button>
      {collections&&<button disabled={disabled} onClick={collections}><Icon name="report"/>기관 자료 취합</button>}
      {open&&<button disabled={disabled} onClick={open}><Icon name="editor"/>한글 문서 열기</button>}
      {join&&<button disabled={disabled} onClick={join}><Icon name="people"/>동료와 함께 쓰기</button>}
    </div>}
    <div className="quick-tools"><a href="/about/#structure" target="_blank" rel="noreferrer">이용 안내</a>
      <button aria-expanded={!hidden} onClick={toggle}>빠른 시작 {hidden?"보기":"숨기기"}</button>
    </div>
  </nav>;
}

const chatClock=new Intl.DateTimeFormat("ko-KR",{timeZone:"Asia/Seoul",dateStyle:"medium",timeStyle:"short"});
export const chatTime=(seconds:number)=>chatClock.format(seconds*1000);

export function SearchRow({row,open,disabled,space}:{row:Chat;space?:string;open:()=>void;disabled:boolean}) {
  const m=row.match, body=m&&m.kind!=="title";
  const date=body?m.created:row.updated;
  const snippet=m&&<>{m.before}<mark>{m.hit}</mark>{m.after}</>;
  return <button disabled={disabled} className="chat-row search-row" onClick={open}>
    <Icon name="chat" size={17}/>
    <div className="search-content">
      <b>{body||!m?row.title:snippet}</b>
      {body?<div className="search-excerpt">{snippet}</div>:row.preview&&<div className="search-preview">{row.preview}</div>}
      {space&&<span className="search-workspace" title={space}>{space}</span>}
      <small>{!m?"":body?m.kind==="question"?"내 질문 · ":"AI 답변 · ":"대화 제목 · "}
        {!!date&&chatTime(date)}</small>
    </div>
  </button>;
}
