import {useRef,useState} from "react";
import {request} from "./Teams";
import {failure} from "./CollectionMail";
import type {Draft,PlanLevel} from "./DepartmentPlan";
import {period,Quotes,type Controls,type Plan} from "./WeeklyPlan";

export type Revision={previous:string[];current:string[];blocked?:string;prepared?:Preview&{requestId:string}};
type Change={id:string;before:string;after:string;conflict:boolean;evidence:Plan["tasks"][number]["evidence"];
  unplaced?:boolean;partial?:string};
type Choice="keep"|"partial"|"accept";
export type Preview={key:string;changes:Change[];notices:string[];files?:number;questions?:Plan["questions"];merged?:Plan["questions"]};
type Props=Controls&{
  job:string;level:PlanLevel;label:string;model:string;version:string;draft:Draft;revision:Revision;
  saved:(item:Draft)=>void;unavailable:boolean;
};
const path="/weekly/department/revision";

// Highlight differences only for display. Never rebuild either sentence from the diff.
function sentence(text:string,other:string){
  const tokens=(s:string)=>s.match(/\d+(?:[.,]\d+)*|./gsu)??[];
  const a=tokens(text),b=tokens(other);
  let i=0,j=0;
  const min=Math.min(a.length,b.length);
  while(i<min&&a[i]===b[i])i++;
  while(j<min-i&&a[a.length-j-1]===b[b.length-j-1])j++;
  const end=a.length-j;
  if(i===end)return text;
  return <>{a.slice(0,i).join("")}<mark>{a.slice(i,end).join("")}</mark>{a.slice(end).join("")}</>;
}

function Item({change,choice,choose}:{change:Change;choice?:Choice;choose:(value?:Choice)=>void}){
  const {id,before,after,conflict,evidence,unplaced,partial}=change;
  return <div className="weekly-update-item">
    {unplaced?<b>저장본에서 이 문장의 위치를 특정할 수 없어 그대로 둡니다.</b>:
      conflict&&<b>직접 수정한 문장과 겹칩니다. 반영할 문장을 선택하세요.</b>}
    {before&&<div className="update-sentence"><small>{unplaced?"기존 초안":"저장본"}</small><span>{sentence(before,after)}</span></div>}
    <div className="update-sentence"><small>{before?"변경안":"새 업무"}</small><span style={{whiteSpace:"pre-line"}}>
      {before?(after?sentence(after,before):"문장 삭제"):after}</span></div>
    {partial&&<div className="update-sentence"><small>부분 반영</small><span>{sentence(partial,before)}</span></div>}
    <Quotes list={evidence}/>
    {unplaced?<div className="update-choice">
      <label><input type="checkbox" checked={choice==="keep"} onChange={e=>choose(e.target.checked?"keep":undefined)}/>
        저장본 유지 · 필요하면 온편집에서 직접 수정</label>
    </div>:conflict&&<div className="update-choice">
      <label><input type="radio" name={id} checked={choice==="keep"} onChange={()=>choose("keep")}/>내 문장 유지</label>
      {partial&&<label><input type="radio" name={id} checked={choice==="partial"} onChange={()=>choose("partial")}/>
        겹치지 않는 변경만 부분 반영</label>}
      <label><input type="radio" name={id} checked={choice==="accept"} onChange={()=>choose("accept")}/>변경안 반영</label>
    </div>}
  </div>;
}

function useReview(preview?:Preview, department=false){
  const [choices,pick]=useState(new Map<string,Choice>());
  const changes=preview?.changes??[];
  const conflicts=changes.filter(c=>c.conflict&&!choices.has(c.id)).length;
  const accept=changes.filter(c=>!c.conflict||choices.get(c.id)==="accept"||choices.get(c.id)==="partial").map(c=>c.id);
  const keep=changes.filter(c=>c.conflict&&choices.get(c.id)==="keep").map(c=>c.id);
  const partial=changes.filter(c=>choices.get(c.id)==="partial").map(c=>c.id);
  const additions=changes.filter(c=>!c.before).length;
  const summary=[additions?"새 업무 "+additions+"건":"",changes.length>additions?
    "변경할 문장 "+(changes.length-additions)+"개":""].filter(Boolean).join(" · ");
  const details=preview&&<>
    <h4>{summary||(preview.notices.length||preview.questions?.length?
      "원문 확인이 필요합니다.":"이 계획에서 바꿀 문장이 없습니다.")}</h4>
    {changes.map(change=><Item key={change.id} change={change} choice={choices.get(change.id)}
      choose={value=>{
        const next=new Map(choices);
        if(value)next.set(change.id,value);else next.delete(change.id);
        pick(next);
      }}/>)}
    {!!preview.merged?.length&&<section className="plan-review">
      <b>중복 통합 {preview.merged.length}건</b>
      {preview.merged.map((item,i)=><div key={i}><p>{item.text}</p><Quotes list={item.evidence}/></div>)}
    </section>}
    {department&&!!preview.questions?.length&&<section className="plan-review">
      <b>확인할 사항 {preview.questions.length}건</b>
      {preview.questions.map((item,i)=><div key={i}><p>{item.text}</p><Quotes list={item.evidence}/></div>)}
    </section>}
    {!!preview.notices.length&&<section className="plan-review">
      <b>확인할 사항</b>
      {preview.notices.map((note,i)=><p key={i}>{note}</p>)}
    </section>}
  </>;
  return {details,changes,conflicts,accept,keep,partial};
}

export function PersonalUpdate({client,busy,lock,workspace,base,preview,saved}:Pick<Controls,"client"|"busy"|"lock">&{
  workspace:string;base:string;preview:Preview;saved:(item:Plan)=>void;
}){
  const {details,changes,conflicts,accept,keep}=useReview(preview);
  const pending=useRef(false);
  const [error,fail]=useState("");
  async function apply(){
    if(pending.current||busy||conflicts)return;
    pending.current=true;lock(true);fail("");
    try{
      const item:Plan=await request(client,"/weekly/plan/update","POST",{workspace,base,key:preview.key,accept,keep});
      saved(item);
    }catch(e){fail(failure(e));}
    finally{pending.current=false;lock(false);}
  }
  return <section className="weekly-update">
    <h3>업무자료 변경{preview.files?" · 최신 자료 "+preview.files+"개 검토":""}</h3>
    <fieldset disabled={busy}>
      {details}
      <div className="weekly-line update-save">
        <small>{conflicts?"직접 수정한 문장 "+conflicts+"개를 확인해 주세요.":accept.length?
          "기존 문서를 보존하고 새 한글 파일에 반영합니다. 제출은 직접 진행하세요.":
          "기존 문서를 유지하고 변경 사항을 확인한 것으로 표시합니다."}</small>
        <button type="button" className="primary" disabled={!!conflicts} onClick={()=>void apply()}>
          {changes.length?"변경안 저장":"확인 완료"}
        </button>
      </div>
    </fieldset>
    {error&&<div role="alert">{error}</div>}
  </section>;
}

export function WeeklyUpdate({client,job,level,label,model,version,draft,revision,saved,unavailable,busy,lock}:Props){
  const [preview,show]=useState<Preview|undefined>(revision.prepared);
  const [consent,agree]=useState(!!revision.prepared);
  const [error,fail]=useState("");
  const requestId=useRef(revision.prepared?.requestId??"");
  const pending=useRef(false);
  const {previous,current,blocked}=revision;
  const {details,changes,conflicts,accept,keep,partial}=useReview(preview,true);
  async function proceed(){
    if(unavailable||pending.current||busy||!model||blocked||!consent||conflicts)return;
    pending.current=true;lock(true);fail("");
    const body={job,level,version,base:draft.source,model,fullText:true,requestId:requestId.current||=crypto.randomUUID()};
    try{
      if(preview){
        const item:Draft=await request(client,path+"/apply","POST",{...body,key:preview.key,accept,keep,partial});
        saved(item);
      }else{
        const result:Preview=await request(client,path,"POST",body);
        show(result);
      }
    }catch(e){
      fail(failure(e));
      if(!preview)agree(false);
    }finally{
      pending.current=false;lock(false);
    }
  }
  return <section className="weekly-update">
    <div className="weekly-line plan-heading">
      <h3>{label} 주간계획 변경 내용</h3><span>{period(draft)}</span>
    </div>
    <b>{draft.changed.join(", ")} 제출 자료 변경</b>
    <small>기준 문서 · {draft.name}</small>
    {revision.prepared&&<small>예약에 따라 변경안을 준비했습니다. 저장 전까지 검토한 한글 파일은 그대로 유지됩니다.</small>}
    {blocked||!model?<p role="alert">{blocked||"현재 AI를 사용할 수 없습니다. 기존 저장본은 그대로 유지됩니다."}</p>:
      <fieldset disabled={unavailable||busy}>
        {preview?<>
          {details}
          <div className="weekly-line update-save">
            <small>{conflicts?"직접 수정한 문장 "+conflicts+"개를 확인해 주세요.":accept.length?
              "새 한글 파일로 저장합니다. 제출은 저장 후 직접 진행하세요.":
              "기존 문서를 유지하고 최신 제출 자료를 확인한 것으로 표시합니다."}</small>
            <button type="button" className="primary" disabled={!!conflicts} onClick={()=>void proceed()}>
              {!changes.length?(preview.notices.length||preview.questions?.length?"검토 후 기존 문서 유지":"변경 없음 확인"):!conflicts&&!accept.length?"기존 문장 유지 확인":"변경안 저장"}
            </button>
          </div>
        </>:<section className="plan-consent">
          <b>추가 업무와 달라진 문장을 검토합니다. 직접 고친 내용은 유지됩니다.</b>
          <small>저장본과 겹치는 수정 사항은 직접 선택할 수 있습니다.</small>
          <details>
            <summary>전송할 자료 목록</summary>
            <small>변경 전 제출본 {previous.length}개 · {previous.join(", ")}</small>
            <small>현재 반영본 {current.length}개 · {current.join(", ")}</small>
          </details>
          <small>{model}에 변경 전 제출본 {previous.length}개와 현재 반영본 {current.length}개의 본문·표 전문, 계획 기간과 AI가 작성한 초안을 보냅니다. 자료에 개인정보가 포함될 수 있습니다. 이 계획에서 직접 고친 문장은 모두의 행정AI 안에서만 대조합니다.</small>
          <div className="weekly-line">
            <label><input type="checkbox" checked={consent} onChange={e=>agree(e.target.checked)}/>변경안 작성에 필요한 자료 전송에 동의합니다.</label>
            <button type="button" className="primary" disabled={!consent} onClick={()=>void proceed()}>변경안 확인</button>
          </div>
        </section>}
      </fieldset>}
    {busy&&<p role="status">{preview?"검토한 내용을 반영하고 있습니다…":"바뀐 자료가 계획에 미치는 영향을 확인하고 있습니다…"}</p>}
    {error&&<div role="alert">{error}</div>}
  </section>;
}
