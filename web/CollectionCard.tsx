import {useEffect,useMemo,useState} from "react";
import {Icon,useAction} from "./ui";
import {request,type TeamClient} from "./Teams";
import type {CollectionPlan,Doc,Turn} from "./chatTypes";
import "./collectionCard.css";

type Job={headline?:string;closed?:number;requestId?:string;id:string;title:string;deadline:string;applied:number;total:number;
  attention:number;reportStatus:string;reportCount:number;mailPending:boolean};
export type CollectionEntry={text:string;files:Doc[];plan:CollectionPlan;job?:string;report?:boolean};
export type CollectionCards={jobs?:Map<string,Job>;failed:boolean;retry:()=>void;open:(entry:CollectionEntry)=>void};

export function proposal(turn:Turn){
  return turn.status==="completed"?turn.receipts?.at(-1)?.collectionPlan:undefined;
}

// One manager-scoped refresh for the visible thread. No mailbox request, token,
// link or job information is attached to the conversation sent to a model.
export function useCollectionCards(client:TeamClient|undefined,thread:string|undefined,modal:boolean,
  open:CollectionCards["open"]):CollectionCards|undefined {
  const [snapshot,set]=useState<{client:TeamClient;thread:string;jobs?:Map<string,Job>}>();
  const [revision,bump]=useState(0);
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
        if(active)set({client:owner,thread:key,jobs});
      }catch{if(active)set({client:owner,thread:key});}
      finally{busy=false;}
    }
    const check=()=>void refresh(client,thread);
    check();
    const timer=window.setInterval(check,15000);
    document.addEventListener("visibilitychange",check);
    return ()=>{active=false;clearInterval(timer);document.removeEventListener("visibilitychange",check);};
  },[client,thread,modal,revision]);
  const launch=useAction(open);
  return useMemo(()=>{
    if(!client||!thread)return;
    const current=snapshot?.client===client&&snapshot.thread===thread?snapshot:undefined;
    return {jobs:current?.jobs,failed:!!current&&!current.jobs,retry:()=>bump(v=>v+1),open:launch};
  },[client,thread,snapshot,launch]);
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
  const ready=job?.reportStatus==="ready"&&job.applied>0&&job.reportCount===job.applied;
  const action=plan.view&&({waiting:"미제출 기관 보기",remind:"재안내 대상 확인",report:"",compare:"직전 확정본과 비교",closing:"마감 점검"})[plan.view];
  const labels=job?[job.mailPending&&!job.applied?"대상 "+job.total+"곳":"현재 "+job.applied+"/"+job.total+"곳 반영",job.mailPending&&"첫 회신 확인 전",
      !job.mailPending&&job.attention>0&&"미반영·보완 "+job.attention+"곳"]:
    [count?count+"곳":"대상 확인",plan.mail&&"메일 회신",plan.report&&"AI 한 쪽 작성"];
  return <section className="collection-card" aria-label="대화에서 자료 취합">
    <div><strong><Icon name="report" size={17}/>{title||"기관 자료 취합"}</strong>
      <span>{[...labels,due&&due+"("+weekday+")까지"].filter(Boolean).join(" · ")}</span>
      {job?.headline&&<b>{job.headline}</b>}
      {job?.closed&&<small>취합 마감 · 확정본 보관 중</small>}
      {job?.reportStatus==="failed"&&<small>보고서 갱신 실패 · 현황에서 원인을 확인하세요.</small>}
      {job?.reportStatus==="review"&&<small>보고서 검토 필요 · 현황에서 변경안을 확인하세요.</small>}
      {job?.reportStatus==="pending"&&<small>보고서를 갱신하고 있습니다.</small>}
      {!job&&cards.jobs&&<small>{plan.mail?"보낸 요청 메일을 고르고 취합을 시작하세요.":
        "내용을 확인하고 시작하면 기관별 작성 링크를 만듭니다."}
        {plan.report&&" AI 전송 동의는 시작 후 확인 창에서 받습니다."}</small>}
    </div>
    {cards.failed?<button className="secondary" onClick={cards.retry}>취합 상태 다시 확인</button>:
      !cards.jobs?<small role="status">취합 상태 확인 중…</small>:
      <div className="collection-card-buttons">
        {ready&&<button className="primary" disabled={disabled} onClick={()=>cards.open({...entry,report:true})}>한 쪽 보고서 열기</button>}
        <button className={ready?"secondary":"primary"} disabled={disabled} onClick={()=>cards.open(entry)}>
          {job?(!job.closed&&action||"취합 현황 열기"):"취합 내용 확인"}</button>
      </div>}
  </section>;
}
