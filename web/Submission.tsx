import {useEffect,useRef,useState} from "react";
import type {OneditHostClient,State} from "onedit-live-sdk";
import type {TeamClient} from "./Teams";
import {Modal} from "./ui";
import {Issues,type Issue} from "./CollectionIssues";
import "./Submission.css";

type Receipt={id:string;time:number;number:number};
type Review=Receipt&{issues:Issue[]};
type Attempt={requestId:string;previous:string|null;reviewId:string|null;generation:number;edition:number;head:number;revision:number};
export type CollectionInfo={
  closed?:boolean;
  room:string;credential?:string;title:string;name:string;deadline:string;current:Receipt|null;review?:Review|null;
};
export type SavedPoint={number:number;point:number;revision:number;source:string};
export type SubmissionSession={
  sessionId:string;collection:CollectionInfo;client:OneditHostClient;url:string;
  access?:TeamClient;lock?:(busy:boolean)=>void;saved?:(checkpoint:SavedPoint)=>void;
};

export type LiveSync={queued:number;awaitingAck:number;receiving:number;reviewRequired:boolean;recoveryPending:boolean;parked:number};
export function syncIssue(state:State & {live?:{sync?:LiveSync}}){
  const live=state.live, sync=live?.sync;
  if(live?.status!=="online"||live.role!=="editor"||!sync)return "동기화를 확인할 수 없습니다.";
  if(sync.reviewRequired||sync.recoveryPending||sync.parked)return "온편집에서 미반영 입력을 확인하세요.";
  if(state.composition||live.pending||sync.queued||sync.awaitingAck||sync.receiving)return "입력 동기화 중…";
  return "";
}

const clock=new Intl.DateTimeFormat("ko-KR",{timeZone:"Asia/Seoul",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23"});

class SubmissionError extends Error{
  constructor(status:number){
    super(status===423?"취합이 마감되었습니다. 정정이 필요하면 담당자에게 재개를 요청하세요.":status===409?"공동 문서나 제출 이력이 바뀌었습니다. 동기화 후 내용을 확인하고 다시 제출하세요.":
      [401,403,404,410].includes(status)?"제출 권한을 확인할 수 없습니다. 작성 링크를 다시 열어 주세요.":
      status===422||status===502?"온편집에서 HWPX 저장을 확인하지 못했습니다. 문서를 확인하고 다시 제출하세요.":
      "제출 결과를 확인하지 못했습니다. 연결 상태를 확인하고 다시 시도하세요.");
  }
}

async function post(session:SubmissionSession,fields?:object,valid=()=>true){
  if(!valid())throw new SubmissionError(409);
  const {url,access,sessionId,collection:{room,credential}}=session;
  const r=await fetch(url,{
    method:"POST",credentials:"same-origin",redirect:"error",cache:"no-store",
    headers:{...access?.headers,"Content-Type":"application/json"},
    body:JSON.stringify({sessionId,room,credential,...fields}),
    signal:AbortSignal.timeout(fields?60000:10000)
  });
  if(!r.ok){
    if(r.status===401)access?.onExpired?.();
    throw new SubmissionError(r.status);
  }
  return r.json();
}

export function SubmissionBar({session,disabled}:{session:SubmissionSession;disabled:boolean}){
  const {collection,client}=session;
  const [closed,markClosed]=useState(!!collection.closed);
  const [current,receipt]=useState(collection.current);
  const [review,pending]=useState(collection.review);
  const [warning,warn]=useState<{request:Attempt;issues:Issue[]}>();
  const [busy,setBusy]=useState(false);
  const [error,fail]=useState("");
  const sending=useRef(false);
  const route=useRef(location.hash);
  const activeSession=useRef<SubmissionSession|null>(session);
  useEffect(()=>{
    activeSession.current=session;
    return ()=>{activeSession.current=null;};
  },[session]);
  function valid(){
    return activeSession.current===session && location.hash===route.current;
  }

  // Other authors can submit while this frame remains open. Ignore any read
  // started before our write, even if its response arrives afterwards.
  useEffect(()=>{
    if(busy)return;
    let active=true,reading=false;
    async function refresh(){
      if(document.hidden||reading||sending.current)return;
      reading=true;
      try{
        const data=await post(session);
        if(active&&!sending.current){receipt(data.current);pending(data.review);markClosed(!!data.closed);}
      }catch{/* Keep the last receipt. A submit always checks the previous id on the server. */}
      finally{reading=false;}
    }
    void refresh();
    const timer=setInterval(refresh,5000);
    document.addEventListener("visibilitychange",refresh);
    return ()=>{active=false;clearInterval(timer);document.removeEventListener("visibilitychange",refresh);};
  },[session,busy]);

  async function submit(confirmed?:Attempt){
    if(disabled||sending.current||!valid())return;
    sending.current=true;setBusy(true);session.lock?.(true);fail("");warn(undefined);
    try{
      const state=await client.request("getState",{}).catch(()=>null);
      const live=state?.live;
      if(!state||!live||live.room!==collection.room){
        fail("동기화를 확인하지 못했습니다. 연결 후 다시 시도하세요.");return;
      }
      const issue=syncIssue(state);
      if(issue){fail(issue+" 동기화 후 다시 제출하세요.");return;}
      const {generation,edition,head,revision}=live;
      const previous=current?.id??null, reviewId=review?.id??null;
      // Consent only covers the exact checkpoint that produced the warning.
      if(confirmed&&(confirmed.previous!==previous||confirmed.reviewId!==reviewId||confirmed.generation!==generation||
        confirmed.edition!==edition||confirmed.head!==head||confirmed.revision!==revision)){
        throw new SubmissionError(409);
      }
      const request=confirmed?{...confirmed,acknowledge:true}:
        {requestId:crypto.randomUUID(),previous,reviewId,generation,edition,head,revision};
      // A dropped response may already have committed. Retry only the exact
      // request, never a newer editor state or a refreshed previous receipt.
      const result=await post(session,request,valid).catch(e=>{
        if(e instanceof SubmissionError)throw e;
        return post(session,request,valid);
      });
      if(!valid())return;
      if(!result.source||result.point!==head||result.revision!==revision)throw new SubmissionError(502);
      if(result.warning){
        if(!result.issues?.length)throw new SubmissionError(502);
        session.saved?.(result);
        warn({request,issues:result.issues});
        return;
      }
      const saved=result.review??result.current;
      if(!saved?.id||result.number!==saved.number)throw new SubmissionError(502);
      receipt(result.current);pending(result.review);
      session.saved?.(result);
    }catch(e){fail((e instanceof SubmissionError?e:new SubmissionError(0)).message);}
    finally{sending.current=false;setBusy(false);session.lock?.(false);}
  }

  if(closed)return <section className="submission-bar" aria-label="문서 취합">
    <strong>{collection.name} · 취합 마감</strong> 작성본을 고쳐도 마감 결과는 바뀌지 않습니다. 정정은 총괄자에게 재개를 요청하세요.
  </section>;
  const latest=current&&((current.number?"v"+current.number:"메일")+" · "+clock.format(current.time*1000));
  return <><section className="submission-bar" aria-label="문서 취합">
    <div className="submission-target">
      <strong>{collection.name}</strong> · {collection.title}
      <small>{collection.deadline}까지</small>
    </div>
    <div className="submission-status" role={error?"alert":"status"} data-review={!!review}>
      {error||(busy?"동기화 및 HWPX 저장 확인 중…":review?
        <>보완 필요 · {review.number?"v"+review.number:"메일"} 접수 {clock.format(review.time*1000)}
          <small>{latest?"이전본 반영 중 · "+latest:"보완 후 수정 제출해 주세요."}</small></>:
        current?"최근 제출 완료 "+latest:<>작성 중 · 아직 미제출<small>저장하면 작성본만 바뀝니다. 제출하기를 눌러 총괄자에게 보내세요.</small></>)}
      {current&&!busy&&(error||!review)&&<small>{error?"최근 반영본 "+latest:"저장해도 이전 제출본은 유지됩니다. 수정 제출하면 새 내용이 반영됩니다."}</small>}
      {review&&!busy&&<details><summary>보완 위치 보기</summary><Issues items={review.issues}/></details>}
    </div>
    <button type="button" className="primary" disabled={disabled||busy} onClick={()=>void submit()}>
      {busy?"제출 중…":current||review?"수정 제출":"제출하기"}
    </button>
  </section>
  {warning&&<Modal title="제출 전 확인" variant="submission-review" close={()=>warn(undefined)}>
    <div className="panel-body">
      <strong>{collection.name} · 보완이 필요한 항목 {warning.issues.length}건</strong>
      <details open><summary>해당 위치 확인</summary><Issues items={warning.issues}/></details>
      <p>그대로 제출하면 보완 필요로 접수됩니다. {current?"이전 반영본은 유지됩니다.":"보완하거나 총괄자가 정상 처리하면 반영됩니다."}</p>
      <div className="submission-actions">
        <button type="button" className="secondary" disabled={disabled||busy} onClick={()=>void submit(warning.request)}>그대로 제출</button>
        <button type="button" data-initial-focus className="primary" onClick={()=>warn(undefined)}>돌아가서 수정</button>
      </div>
    </div>
  </Modal>}</>;
}
