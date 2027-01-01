import {reportDelay,type ReportNotice} from "./collectionReportState";
import {useEffect,useMemo,useState} from "react";
import {Icon,useAction} from "./ui";
import {request,type TeamClient} from "./Teams";
import type {CollectionPlan,Doc,Turn} from "./chatTypes";
import "./collectionCard.css";

type Brief={
  checked:number;applied:number;total:number;status:string;headline?:string;closed:boolean;
  groups:{waiting:string[];editing:string[];review:string[]};held:string[];delayed:number;
  candidates:number;mailGap:boolean;lastMail:number|null;comparison:string|null;
  change:{time:number;headline?:string;added:string[];changed:string[];removed:string[]}|null;
};
type Job={brief?:Brief;briefFailed?:boolean;headline?:string;closed?:number;requestId?:string;id:string;title:string;deadline:string;applied:number;total:number;
  attention:number;reportNotice?:ReportNotice;reportStatus:string;reportCount:number;mailPending:boolean};
export type CollectionEntry={text:string;files:Doc[];plan:CollectionPlan;job?:string;report?:boolean};
export type CollectionCards={jobs?:Map<string,Job>;failed:boolean;retry:()=>void;open:(entry:CollectionEntry)=>void};

export function proposal(turn:Turn){
  return turn.status==="completed"?turn.receipts?.at(-1)?.collectionPlan:undefined;
}

export function lastCollectionTurn(turns?:Turn[]){
  if(turns)for(let i=turns.length-1;i>=0;i--){
    const plan=proposal(turns[i]);
    if(plan)return turns[i];
  }
}

// One manager-scoped refresh for the visible thread. No mailbox request, token,
// link or job information is attached to the conversation sent to a model.
export function useCollectionCards(client:TeamClient|undefined,thread:string|undefined,modal:boolean,
  open:CollectionCards["open"], turn?:Turn):CollectionCards|undefined {
  const [snapshot,set]=useState<{client:TeamClient;thread:string;question?:string;jobs?:Map<string,Job>}>();
  const [revision,bump]=useState(0);
  // Every new follow-up needs a fresh snapshot, even two questions with the
  // same view. A previous confirmation must never be labelled as yesterday.
  const latest=turn&&proposal(turn);
  const question=turn?.id;
  const detailId=latest?.view?latest.requestId:undefined;
  const basis=latest?.view==="yesterday"?"yesterday":"compare";
  useEffect(()=>{
    if(!client||!thread||modal)return;
    let active=true,busy=false;
    async function refresh(owner:TeamClient,key:string){
      if(document.hidden||busy)return;
      busy=true;
      try{
        const items:Job[]=await request(owner,"/collections");
        const jobs=new Map<string,Job>();
        for(const job of items)if(job.requestId)jobs.set(job.requestId,job);
        const job=detailId&&jobs.get(detailId);
        if(job&&active){
          try{
            const b:Brief=await request(owner,"/collections/"+job.id+"/brief?basis="+basis);
            Object.assign(job,{brief:b,headline:b.headline,reportStatus:b.status,applied:b.applied,
              reportCount:b.status==="ready"?b.applied:0,closed:b.closed?b.checked:undefined,
              attention:b.groups.waiting.length+b.groups.editing.length+b.groups.review.length});
          }catch{job.briefFailed=true;}
        }
        if(active)set({client:owner,thread:key,question,jobs});
      }catch{if(active)set({client:owner,thread:key,question});}
      finally{busy=false;}
    }
    const check=()=>void refresh(client,thread);
    check();
    const timer=window.setInterval(check,15000);
    document.addEventListener("visibilitychange",check);
    return ()=>{active=false;clearInterval(timer);document.removeEventListener("visibilitychange",check);};
  },[client,thread,modal,revision,question,detailId,basis]);
  const launch=useAction(open);
  return useMemo(()=>{
    if(!client||!thread)return;
    const current=snapshot?.client===client&&snapshot.thread===thread&&snapshot.question===question?snapshot:undefined;
    return {jobs:current?.jobs,failed:!!current&&!current.jobs,retry:()=>bump(v=>v+1),open:launch};
  },[client,thread,snapshot,launch,question]);
}

const timestamp=(time:number)=>new Date(time*1000).toLocaleString("ko-KR",{timeZone:"Asia/Seoul",
  month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit",hourCycle:"h23"});
function Briefing({data:b,view}:{data:Brief;view:CollectionPlan["view"]}){
  const {waiting,editing,review}=b.groups;
  const delta=b.change;
  const yesterday=view==="yesterday";
  const compare=yesterday||view==="compare"||view==="analysis";
  return <div className="collection-brief">
    <small>{timestamp(b.checked)} 기준 · 한국시간{b.lastMail?" · 회신 확인 "+timestamp(b.lastMail):""}</small>
    {b.mailGap&&<strong>아직 확인하지 못한 메일이 있습니다.</strong>}
    {!!b.candidates&&<strong>반영 여부를 확인할 회신 {b.candidates}건</strong>}
    {!!b.delayed&&<strong>작성 상태 확인 중 {b.delayed}곳 · 재안내 전에 다시 확인하세요.</strong>}
    <span>미제출 {waiting.length}곳 · 작성 중 {editing.length}곳 · 보완 필요 {review.length}곳</span>
    {!!b.held.length&&<strong>이전본 반영 중 · {b.held.join(", ")}</strong>}
    {([["미제출",waiting],["작성 중",editing],["보완 필요",review]] as const).map(([label,names])=>
      names.length>0&&<details key={label} open={(label==="미제출"&&view==="waiting")||(label==="보완 필요"&&view==="review")}>
        <summary>{label} {names.length}곳 보기</summary><p>{names.join(", ")}</p>
      </details>)}
    {compare&&(delta?<div>
      <strong>{yesterday?"어제 마지막 보고서":"직전 확정본"} 대비 · {timestamp(delta.time)} 기준</strong>
      <span>추가 {delta.added.length}곳 · 변경 {delta.changed.length}곳 · 제외 {delta.removed.length}곳</span>
      {yesterday&&delta.headline&&<p>어제 · {delta.headline}</p>}
      {b.comparison&&<p>{b.comparison}</p>}
      {([["추가",delta.added],["변경",delta.changed],["제외",delta.removed]] as const).map(([key,names])=>
        names.length>0&&<p key={key}>{key} · {names.join(", ")}</p>)}
    </div>:<span>{yesterday?"어제 작성한 보고서가 없어 전일 대비 변동을 계산할 수 없습니다.":"비교할 직전 확정본이 없습니다."}</span>)}
    {!b.closed&&view==="analysis"&&<small>보고 지침과 AI 전송 범위를 확인하면 제출 자료를 분석해 한 쪽 보고서를 작성합니다.</small>}
    {!b.closed&&view==="remind"&&<small>{waiting.length?"받는 사람과 안내문을 확인해야 발송됩니다.":"재안내할 미제출 기관이 없습니다."}</small>}
    {!b.closed&&view==="closing"&&<small>마감 전 확인에서 확정할 때까지 제출을 계속 받습니다.</small>}
  </div>;
}

export function CollectionCard({cards,plan,turn,files,disabled}:{
  cards:CollectionCards;plan:CollectionPlan;turn:Turn;files:ReadonlyMap<string,Doc>;disabled:boolean;
}){
  const job=cards.jobs?.get(plan.requestId);
  const templates=plan.files.flatMap(id=>files.get(id)??[]).filter(f=>!f.archived&&/\.hwpx$/i.test(f.name));
  const entry={text:turn.question,files:templates,plan,job:job?.id};
  const due=job?.deadline||plan.deadline;
  const weekday=due&&"일월화수목금토"[new Date(due).getUTCDay()];
  const count=plan.count||plan.names.length;
  const title=job?.title||plan.title||(templates.length===1?templates[0].name.replace(/\.hwpx$/i,""):"");
  const ready=!job?.briefFailed&&job?.reportStatus==="ready"&&job.applied>0&&job.reportCount===job.applied;
  const action=plan.view&&({status:"취합 현황 열기",analysis:"AI 분석 설정",yesterday:"취합 현황 열기",review:"보완 기관 확인",waiting:"미제출 기관 보기",remind:"재안내 대상 확인",report:"",compare:"직전 확정본과 비교",closing:"마감 점검"})[plan.view];
  const primaryReport=ready&&(!action||action==="취합 현황 열기"||job.closed);
  const labels=job?[job.mailPending&&!job.applied?"대상 "+job.total+"곳":"현재 "+job.applied+"/"+job.total+"곳 반영",job.mailPending&&"첫 회신 확인 전",
      !job.brief&&!job.mailPending&&job.attention>0&&"미반영·보완 "+job.attention+"곳"]:
    [count?count+"곳":"대상 확인",plan.mail&&"메일 회신",plan.report&&"AI 한 쪽 작성"];
  return <section className="collection-card" aria-label="대화에서 문서 취합">
    <div><strong><Icon name="report" size={17}/>{title||"기관 문서 취합"}</strong>
      <span>{[...labels,due&&due+"("+weekday+")까지"].filter(Boolean).join(" · ")}</span>
      {job?.briefFailed&&<button className="secondary" onClick={cards.retry}>세부 현황 다시 확인</button>}
      {job?.headline&&!job.briefFailed&&<b>{job.headline}</b>}
      {job?.brief&&<Briefing key={turn.id} data={job.brief} view={plan.view}/>}
      {job?.closed&&<small>취합 마감 · 확정본 보관 중</small>}
      {job?.reportStatus==="failed"&&<small>보고서 갱신 실패 · 현황에서 원인을 확인하세요.</small>}
      {job?.reportStatus==="review"&&<small>보고서 검토 필요 · 현황에서 변경안을 확인하세요.</small>}
      {job?.reportStatus==="pending"&&<small>{reportDelay(job.reportNotice)||"보고서를 갱신하고 있습니다."}</small>}
      {!job&&cards.jobs&&<small>{plan.mail?"보낸 요청 메일을 고르고 취합을 시작하세요.":
        "내용을 확인하고 시작하면 기관별 작성 링크를 만듭니다."}
        {plan.report&&" AI 전송 동의는 시작 후 확인 창에서 받습니다."}</small>}
    </div>
    {cards.failed?<button className="secondary" onClick={cards.retry}>취합 상태 다시 확인</button>:
      !cards.jobs?<small role="status">취합 상태 확인 중…</small>:
      <div className="collection-card-buttons">
        {ready&&<button className={primaryReport?"primary":"secondary"} disabled={disabled} onClick={()=>cards.open({...entry,report:true})}>한 쪽 보고서 열기</button>}
        <button className={primaryReport?"secondary":"primary"} disabled={disabled} onClick={()=>cards.open(entry)}>
          {job?(!job.closed&&action||"취합 현황 열기"):"취합 내용 확인"}</button>
      </div>}
  </section>;
}
