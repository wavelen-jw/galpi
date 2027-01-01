import {useState} from "react";
import {Icon} from "./ui";
import {Issues} from "./CollectionIssues";
import {applied,channels,failure,submitted,type Preview} from "./CollectionMail";
import type {Board,Submission,Target} from "./Collections";

type Actions={
  busy:boolean;
  act:(suffix:string,body?:object)=>Promise<Board>;
  view:(item:Preview)=>void;
};

const dateTime=new Intl.DateTimeFormat("ko-KR",{timeZone:"Asia/Seoul",year:"numeric",month:"numeric",day:"numeric",
  hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23"});
const stamp=(seconds:number)=>dateTime.format(seconds*1000);

export function Review({target,item,link,act,view,busy,accepted}:Actions&{
  target:Target;item:Submission;link:string;accepted:()=>void;
}){
  const [notice,say]=useState("");
  const [manual,showLink]=useState(false);
  const [error,fail]=useState("");
  const [opened,check]=useState({review:item.id,previous:target.applied});
  const changed=opened.review!==item.id||opened.previous!==target.applied;
  const previous=applied(target);
  const request=target.request+(link?"\n\n작성 링크\n"+link:"");
  async function copy(){
    try{
      await navigator.clipboard.writeText(request);
      say(link?"보완 요청문과 작성 링크를 복사했습니다.":"보완 요청문을 복사했습니다.");
    }catch{
      showLink(true);
      say("브라우저가 복사를 허용하지 않았습니다. 아래 요청문을 직접 복사하세요.");
    }
  }
  async function accept(){
    fail("");
    try{
      await act("/"+target.id+"/accept",{id:item.id,previous:target.applied});
      accepted();
    }catch(e){fail(failure(e));}
  }
  if(changed)return <div role="alert">검토 중 버전이 변경되었습니다.
    <button className="secondary" onClick={()=>{
      check({review:item.id,previous:target.applied});fail("");say("");showLink(false);
    }}>새 버전 확인</button>
  </div>;
  return <section className="collection-review" aria-label="보완 필요">
    <h3>보완 필요{previous&&" · 이전본 반영 중"}</h3>
    <small>{channels(item)} · {stamp(item.time)} 접수</small>
    <Issues items={item.issues??[]}/>
    <div className="collection-detail-actions">
      <button className="secondary" onClick={()=>view(submitted(target,item))}>보완본 열기</button>
      {previous&&<button className="secondary" onClick={()=>view(submitted(target,previous))}>이전 반영본 열기</button>}
    </div>
    <div className="collection-tools">
      <b>보완 요청문</b>
      <button className="secondary" onClick={()=>void copy()}><Icon name="copy" size={15}/>보완 요청문 복사</button>
    </div>
    {notice&&<div role="status">{notice}</div>}
    <textarea aria-label="보완 요청문" className="collection-request-text" readOnly rows={manual?6:4}
      onFocus={e=>e.target.select()} value={manual?request:target.request}/>
    {!manual&&link&&<small>복사하면 이 기관의 작성 링크가 포함됩니다.</small>}
    <div className="collection-tools">
      <small>정상 처리하면 이 보완본이 즉시 반영됩니다.</small>
      <button className="secondary" disabled={busy} onClick={()=>void accept()}>
        <Icon name="check" size={15}/>정상 처리
      </button>
    </div>
    {error&&<div role="alert">{error}</div>}
  </section>;
}

export type Compilation={
  status:"pending"|"ready"|"failed";source:string|null;time:number|null;names:string[];
  pages:number|null;error:string;failed:string;requested:number;
};

export function Aggregate({board,act,busy,view,save,identified}:Actions&{
  board:Board;save:(item:Preview)=>Promise<void>;identified:(source:string,mode:string)=>Promise<void>;
}){
  const [error,fail]=useState("");
  const [downloading,wait]=useState(false);
  const [mode,select]=useState("index");
  const item=board.compilation;
  if(!item)return null;
  const ready=item.status==="ready";
  const title=ready?"전체취합본":"이전 취합본";
  const scope=item.names.length+"/"+board.total+"곳 반영"+(item.pages?" · "+item.pages+"쪽":"")+
    (item.time?" · "+stamp(item.time)+" 기준":"");
  const file=item.source?{
    title:board.title+" · "+title,filename:board.title+"_"+title+".hwpx",source:item.source,compilation:scope
  }:undefined;
  async function retry(){
    fail("");
    try{await act("/compile");}catch(e){fail(failure(e));}
  }
  async function download(item:Preview){
    fail("");wait(true);
    try{
      if(ready&&mode!=="original")await identified(item.source,mode);
      else await save(item);
    }catch(e){fail(ready&&mode!=="original"?"기관 구분을 포함한 파일을 확인하지 못했습니다. 최신 상태를 확인하거나 원본 그대로 받으세요.":failure(e));}
    finally{wait(false);}
  }
  const names=<ol>{item.names.map((name,i)=><li key={i}>{name}</li>)}</ol>;
  return <section className="collection-aggregate" aria-label="전체취합본" data-status={item.status}>
    {ready&&file?<details className="collection-book">
      <summary>전체취합본 <span>{scope}</span></summary>
      <label>다운로드 형식 <select value={mode} disabled={downloading} onChange={e=>select(e.target.value)}>
        <option value="index">기관별 목차 포함</option>
        <option value="divider">기관별 구분 페이지 포함</option>
        <option value="original">원본 그대로</option>
      </select></label>
      <FileActions file={file} title={title} busy={downloading} view={view} save={download}/>
      <details><summary>반영 기관과 순서</summary>{names}</details>
    </details>:<div className="collection-tools">
      <div>
        <strong><Icon name="file" size={17}/>전체취합본{item.status==="pending"?" 갱신 중":" 병합 불가"}</strong>
        <small>{board.applied}/{board.total}곳 · {stamp(item.requested)} 기준</small>
      </div>
      {item.status==="failed"&&<button className="secondary" disabled={busy} onClick={()=>void retry()}>
        <Icon name="refresh" size={15}/>다시 만들기</button>}
    </div>}
    {item.status==="failed"&&<div role="alert">
      {item.failed&&<b>{item.failed} · </b>}{item.error} 제출 이력과 반영 현황은 유지됩니다.
      {!board.weekly&&board.applied>0&&<div>상단 ‘전체 반영본 ZIP’에서 기관별 원본을 그대로 받을 수 있습니다.</div>}
    </div>}
    {!ready&&file&&<div className="collection-tools collection-prior">
      <div><b>이전 취합본</b><small>{scope}</small></div>
      <FileActions file={file} title={title} busy={downloading} view={view} save={download}/>
    </div>}
    {!ready&&file&&<details><summary>이전 취합본의 반영 기관과 순서</summary>{names}</details>}
    {error&&<div role="alert">{error}</div>}
  </section>;
}

function FileActions({file,title,busy,view,save}:Pick<Actions,"view"|"busy">&{
  file:Preview;title:string;save:(item:Preview)=>Promise<void>;
}){
  return <div className="collection-mail-actions">
    <button className="secondary" onClick={()=>view(file)}>{title} 열기</button>
    <button className="secondary" aria-label={title+" 다운로드"} disabled={busy} onClick={()=>void save(file)}>
      <Icon name="download" size={16}/>{busy?"받는 중…":"HWPX 다운로드"}
    </button>
  </div>;
}
