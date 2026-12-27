import {useEffect,useState} from "react";
import {Icon} from "./ui";
import type {Chat} from "./chatTypes";
import {request,type TeamClient} from "./Teams";
import "./discovery.css";

type Start="hwpx"|"mail";
type Launch={client:TeamClient;start:(mode:Start)=>void};

function CollectionStart({client,start,disabled,open}:{disabled:boolean;open:()=>void}&Launch){
  const [mail,available]=useState(false);
  useEffect(()=>{
    let active=true;
    // Read capabilities only. Opening the home screen never queries the mailbox.
    request(client,"/collections/mail").then(status=>{
      if(active)available(!!(status.imap||status.works?.available));
    }).catch(()=>{if(active)available(false);});
    return ()=>{active=false;};
  },[client]);
  return <section className="collection-feature" aria-label="자료 취합 시작">
    <div>
      <button className="collection-home" aria-label="기관 자료 취합" disabled={disabled} onClick={open}>
        <Icon name="report" size={19}/>기관 자료 취합 <span>내 취합 보기<Icon name="right" size={13}/></span>
      </button>
      <h2>회신이 올 때마다 <span>한 쪽 보고서도 바뀝니다</span></h2>
      <p>{mail?"메일과 공동작성으로 자료를 모으세요.":"한글 서식 하나로 기관별 작성 링크를 만드세요."} AI 작성을 켜면 최신 제출본으로 초안을 갱신합니다.</p>
    </div>
    <div className="collection-choices">
      <button className="primary" disabled={disabled} onClick={()=>start("hwpx")}><Icon name="file" size={17}/>한글 서식으로 시작</button>
      {mail&&<button className="secondary" disabled={disabled} onClick={()=>start("mail")}><Icon name="mail" size={17}/>보낸 메일로 시작</button>}
    </div>
  </section>;
}

export function QuickStart({account,upload,open,join,collections,launch,disabled,draft,hasForm}:{
  account?:string;upload:()=>void;open?:()=>void;join?:()=>void;collections?:()=>void;disabled:boolean
  draft:boolean;hasForm:boolean;launch?:Launch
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
    {!hidden&&collections&&launch&&<CollectionStart {...launch} disabled={disabled} open={collections}/>}
    {!hidden&&<div className="quick-actions">
      <button disabled={disabled} onClick={upload}><Icon name="clip"/>자료로 보고서 작성</button>
      {open&&<button disabled={disabled} onClick={open}><Icon name="editor"/>한글 문서 열기</button>}
      {join&&<button disabled={disabled} onClick={join}><Icon name="people"/>동료와 함께 쓰기</button>}
    </div>}
    <div className="quick-tools"><a href="/about/#structure" target="_blank" rel="noreferrer">이용 안내</a>
      <button aria-expanded={!hidden} onClick={toggle}>빠른 시작 {hidden?"보기":"숨기기"}</button>
    </div>
  </nav>;
}

export function SearchRow({row,open,disabled}:{row:Chat;open:()=>void;disabled:boolean}) {
  const m=row.match, body=m&&m.kind!=="title";
  const date=body?m.created:row.updated;
  const snippet=m&&<>{m.before}<mark>{m.hit}</mark>{m.after}</>;
  return <button disabled={disabled} className="chat-row search-row" onClick={open}>
    <Icon name="chat" size={17}/>
    <div className="search-content">
      <b>{body||!m?row.title:snippet}</b>
      {body&&<div className="search-excerpt">{snippet}</div>}
      <small>{!m?"":body?m.kind==="question"?"내 질문 · ":"AI 답변 · ":"대화 제목 · "}
        {!!date&&new Date(date*1000).toLocaleString("ko-KR",{dateStyle:"medium",timeStyle:"short"})}</small>
    </div>
  </button>;
}
