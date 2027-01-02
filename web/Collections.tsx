import {CollectionLinkDialog,type LinkQuestion} from "./CollectionLinkDialog";
import {defaults,expiryText,Period} from "./LinkOptions";
import {CollectionBatch} from "./CollectionBatch";
import {IntakeControls} from "./FormIntake";
import {useEffect,useRef,useState,useImperativeHandle} from "react";
import {Icon,Modal,useAction,type LeaveTool} from "./ui";
import {request,type PanelTarget,type TeamClient} from "./Teams";
import {useReadOnlyDocument} from "./ReadOnlyDocument";
import type {PlanActions} from "./WeeklyPlan";
import {DepartmentPlan,DepartmentStart,type PlanLevel} from "./DepartmentPlan";
import {WeeklyReports} from "./WeeklyReports";
import {WeeklyComparison} from "./WeeklyComparison";
import {collectionDrafts} from "./collectionDraft";
import {Back,Create} from "./CollectionCreate";
import {reportDelay,type ReportNotice} from "./collectionReportState";
import {Closing} from "./CollectionClosing";
import {Dispatch} from "./CollectionDispatch";
import type {CollectionEntry} from "./CollectionCard";
import type {Doc} from "./chatTypes";
import type {Space} from "./workspace";
import {DiffSummary,type Difference} from "./Versions";
import {MailBox,MailDraft,agency,applied,channels,edition,submissionLabel,failure as message,submitted,
  type Candidate,type MailInfo,type Preview} from "./CollectionMail";
import {WorksAccount,useMailbox,type Mailbox,type Provider} from "./WorksMail";
import {Issues,type Issue} from "./CollectionIssues";
import {Aggregate,Review,type Compilation} from "./CollectionReview";
import {NumericAudit,CollectionReport,isCurrentReport,periodNotice,reportPreview,ReportComparison,type Report,type ReportMode} from "./CollectionReport";
import "./collections.css";
import "./CollectionReader.css";

type Summary={id:string;title:string;deadline:string;total:number;applied:number};
export type Submission={id:string;source:string;number:number;time:number;mailTime:number|null;channels:string[];senders:string[];
  state:"applied"|"previous"|"candidate"|"ignored"|"review";difference:Difference|null;issues?:Issue[];overridden?:boolean};
const statuses={waiting:"미제출",editing:"작성 중",review:"보완 필요",submitted:"반영 완료"};
export type Target={expires?:number;emails?:string[];protected?:boolean;applied:string|null;draft:string|null;stamp:string;opened:boolean;dirty:boolean;id:string;name:string;team:string|null;doc:string|null;token:string|null;
  status:keyof typeof statuses;revising:boolean;history:Submission[];review:string|null;request:string};
export type Board=Summary & {weekly?:{series:string;week:string;time:string;level?:PlanLevel};closed?:{id:string;time:number;report:string;book:string;count:number}|null;sent?:number;targets:Target[];delayed:number;mail:MailInfo|null;candidates:Candidate[];compilation:Compilation|null;report:Report|null};
export type Props={pageLeave?:React.Ref<LeaveTool>;formAgent?:(file?:File,refs?:File[],accept?:(file:File)=>void,author?:boolean)=>void;weekly?:boolean;resumePlan?:import("./WeeklyTasks").PlanEntry;planActions?:PlanActions;editReport?:(file:File)=>Promise<void>;client:TeamClient;drafts:Record<"file"|"mail",ReturnType<typeof collectionDrafts>>;composer?:{text:string;files:Doc[];plan?:undefined}|CollectionEntry;close:()=>void;refresh:()=>void;spaces?:Space[];
  read:(path:string,method:string,body?:unknown,home?:undefined,signal?:AbortSignal)=>Promise<unknown>;download:(blob:Blob,name:string)=>void};

const hhmm=new Intl.DateTimeFormat("ko-KR",{timeZone:"Asia/Seoul",month:"numeric",day:"numeric",
  hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23"});
const when=(s:Submission)=>hhmm.format(s.time*1000);
const url=(t:Target)=>t.doc&&t.token?location.origin+"/#join="+t.doc+"."+t.token:"";
const pending=(t:Target)=>t.review?t.history.find(s=>s.id===t.review):undefined;

type Job=Summary & {archived?:boolean;closed?:number;reportNotice?:ReportNotice;reportStatus:Report["status"]|null;reportCount:number;attention:number;mailPending:boolean;headline?:string};
type Start="hwpx"|"previous"|Provider;
type Entry="status"|"yesterday"|"analysis"|"review"|"waiting"|"remind"|"compare"|"closing"|"board"|"report"|"attention"|"created"|"settings";
const reportHint={waiting:"첫 제출 대기",pending:"보고서 갱신 중",failed:"보고서 갱신 실패",review:"보고서 검토 필요",ready:"한 쪽 보고서 열기"};

export function Collections(props:Props){
  const [jobs,list]=useState<Job[]>();
  const mailbox=useMailbox(props.client);
  const [screen,open]=useState<{board:Board;entry:Entry}>();
  const entry=props.composer?.plan?props.composer:undefined;
  const [chatStep,enter]=useState<"opening"|"form"|null>(entry?"opening":null);
  const [creating,create]=useState<Start>();
  const [generation,reset]=useState(0);
  const [weekly,showWeekly]=useState(!!props.weekly);
  const [resumePlan,consumed]=useState(props.resumePlan);
  useEffect(()=>consumed(undefined),[]);
  const [period,startWeek]=useState("");
  const [weeklyDraft]=useState(()=>collectionDrafts());
  const draft=weekly?weeklyDraft:creating==="hwpx"?props.drafts.file:props.drafts.mail;
  const [discarding,confirmDiscard]=useState<"clear"|"new">();
  function discard(){
    confirmDiscard("clear");
  }
  function clearDraft(){
    confirmDiscard(undefined);
    if(discarding==="new"){props.drafts.file.save();resume(undefined);create("hwpx");return;}
    draft.save();
    reset(n=>n+1);
  }
  const [error,fail]=useState("");
  const [loading,lock]=useState(false);
  const [retry,reload]=useState(0);
  const fromChat=chatStep==="opening";
  const home=()=>{enter(null);list(undefined);open(undefined);create(undefined);fail("");};
  useEffect(()=>{
    if(fromChat&&entry&&!entry.job){
      if(entry.plan.mail&&!mailbox.works&&!mailbox.error)return;
      const provider=mailbox.works?.connected&&!mailbox.works.reauth?"works":mailbox.imap?"imap":undefined;
      create(entry.plan.mail&&provider?provider:"hwpx");
      enter("form");
      return;
    }
    if(creating||screen)return;
    let active=true,fetching=false;
    async function refresh(){
      if(fetching||document.hidden)return;
      fetching=true;
      try{
        if(fromChat&&entry?.job){
          const board=await request(props.client,"/collections/"+entry.job);
          if(active){open({board,entry:entry.report?"report":board.closed?"board":entry.plan.view??"board"});enter(null);}
          return;
        }
        const items=await request(props.client,"/collections");
        if(active){list(items);fail("");}
      }catch(e){if(active){fail(message(e));enter(null);}}
      finally{fetching=false;}
    }
    void refresh();
    const timer=window.setInterval(refresh,5000);
    document.addEventListener("visibilitychange",refresh);
    return ()=>{active=false;clearInterval(timer);document.removeEventListener("visibilitychange",refresh);};
  },[props.client,creating,screen,retry,fromChat,entry,mailbox.works,mailbox.imap,mailbox.error]);

  async function visit(id:string,entry:Entry){
    resume(undefined);lock(true);fail("");
    try{open({board:await request(props.client,"/collections/"+id),entry});}
    catch(e){fail(message(e));}
    finally{lock(false);}
  }
  const works=mailbox.works?.connected&&!mailbox.works.reauth;
  const [connecting,resume]=useState<string>();
  const attached=entry&&chatStep!=="form"?[]:props.composer?.files??[];
  const savedFile=props.drafts.file.current;
  const [archiving,askArchive]=useState<Job>();
  const [archived,showArchive]=useState(false);
  const activeJobs=jobs?.filter(j=>!j.archived);
  const archivedCount=jobs?.filter(j=>j.archived).length??0;
  async function archive(job:Job){
    if(loading)return;
    lock(true);
    try{
      await request(props.client,"/collections/"+job.id+"/archive","POST",{archived:!job.archived});
      list(old=>old?.map(j=>j.id===job.id?{...j,archived:!job.archived}:j));
      if(job.archived&&archivedCount===1)showArchive(false);
      reload(n=>n+1);
    }catch(e){fail(message(e));}
    finally{lock(false);askArchive(undefined);}
  }
  const [copying,copy]=useState<{id:string;title:string}>();
  const [includeAddresses,addresses]=useState(false);
  async function duplicate(){
    if(!copying||loading)return;
    lock(true);fail("");
    try{
      const old:{file:string;names:string[];contacts:Record<string,string[]>}=await request(props.client,"/collections/"+copying.id+"/roster");
      const contacts:Map<string,Set<string>>=new Map();
      if(includeAddresses)for(const [name,list] of Object.entries(old.contacts))contacts.set(name,new Set(list));
      props.drafts.file.save({
        prior:{id:copying.id,title:copying.title,file:old.file},choice:"previous",
        editedTitle:Array.from(copying.title).slice(0,195).join("")+" (복제)",contacts,
        text:old.names.join("\n"),openAi:false,requestId:""
      });
      copy(undefined);addresses(false);open(undefined);enter(null);create("hwpx");reset(n=>n+1);
    }catch(e){fail(message(e));copy(undefined);}
    finally{lock(false);}
  }
  const startLabel=savedFile?"작성 중인 취합 요청 이어서 작성":attached.length?"첨부한 서식으로 시작":"새 한글 서식으로 요청하기";
  const mailLabel=props.drafts.mail.current?"작성 중인 메일 취합 요청 이어서 작성":"보낸 메일에서 회신 모으기";
  // Resume only the explicit start action, after this login's grant changes on the server.
  useEffect(()=>{
    if(connecting===undefined)return;
    if(loading||screen||creating||mailbox.error){resume(undefined);return;}
    if(!mailbox.busy&&works&&mailbox.works?.generation!==connecting){
      resume(undefined);create("works");
    }
  },[connecting,works,mailbox.works?.generation,mailbox.error,mailbox.busy,loading,screen,creating]);
  function fromMail(){
    if(works||mailbox.imap)create(works?"works":"imap");
    else{
      resume(mailbox.works?.generation);
      void mailbox.connect();
    }
  }
  const discardDialog=discarding&&<Modal title="작성 중인 취합 요청을 지울까요?" close={()=>confirmDiscard(undefined)}>
    <div className="panel-body"><p>원본 파일과 기존 취합은 유지됩니다.</p>
    <button onClick={()=>confirmDiscard(undefined)}>취소</button> <button className="danger" onClick={clearDraft}>작성 내용 지우기</button></div></Modal>;
  useImperativeHandle(props.pageLeave,()=>next=>{
    if(!loading){props.close();next();}
  });
  return <Modal docked={!!props.pageLeave} title={weekly&&!screen?"주간업무보고":"문서 취합"} variant={"collection"+(props.pageLeave?" tool-page":"")+(screen?" is-board":creating?"":" is-jobs")} close={()=>{if(!loading)props.close();}}>
    {discardDialog}
    {archiving&&<Modal title={archiving.archived?"취합 요청을 복원할까요?":"취합 요청을 보관할까요?"} variant="organize form-decision" close={()=>{if(!loading)askArchive(undefined);}}>
      <div className="panel-body"><strong>{archiving.title}</strong>
        <p>{archiving.archived?"내 취합 업무 목록에 다시 표시합니다.":"내 취합 업무에서 보관함으로 옮깁니다. 언제든 복원할 수 있습니다."}</p>
        <p>제출 링크와 제출 이력, 기존 일정은 유지됩니다. 제출을 중지하려면 별도로 마감하세요.</p>
        <div className="organize-actions">
          <button data-initial-focus disabled={loading} onClick={()=>askArchive(undefined)}>취소</button>
          <button className="primary" disabled={loading} onClick={()=>void archive(archiving)}>{archiving.archived?"목록에 복원":"보관함으로 이동"}</button>
        </div>
      </div></Modal>}
    {copying&&<Modal variant="collection-copy" title="새 요청으로 복제할까요?" close={()=>{if(!loading)copy(undefined);}}>
      <div className="panel-body">
        <strong>{copying.title}</strong>
        <p>처음 배포한 서식과 대상 명단을 새 초안으로 가져옵니다. 기한을 다시 정하고 기관명을 확인하세요.</p>
        <p>제출본, 링크, 암호, 자동 발송, AI 분석 동의는 가져오지 않습니다. 취합 시작 전에는 요청이 생성되지 않습니다.</p>
        <label className="copy-addresses"><input type="checkbox" checked={includeAddresses} onChange={e=>addresses(e.target.checked)}/>기존 담당자 이메일도 가져오기</label>
        {savedFile&&<p role="alert">작성 중인 취합 초안이 교체됩니다. 보존하려면 취소하세요.</p>}
        <div className="organize-actions"><button disabled={loading} className="secondary" onClick={()=>copy(undefined)}>취소</button>
        <button disabled={loading} className="primary" onClick={duplicate}>{savedFile?"초안 교체 후 복제":"복제해서 검토"}</button></div>
      </div></Modal>}
    {fromChat?<p className="panel-body" role="status">취합 내용을 불러오는 중…</p>:screen?<Dashboard {...props} mailbox={mailbox} clone={()=>{addresses(false);copy(screen.board);}} initial={screen.board} entry={screen.entry} home={home}/>:
      creating?<Create weeklyToday={weekly?period:undefined} key={generation} discard={discard} draft={draft} {...props} composer={entry&&chatStep!=="form"?undefined:props.composer} reuse={creating==="previous"} initialProvider={creating==="hwpx"||creating==="previous"?undefined:creating} mailbox={mailbox}
        busy={loading} lock={lock} home={home} done={(board,ai)=>{if(creating!=="previous"&&(!entry||chatStep!=="form"))draft.save();props.refresh();open({board,entry:ai?"settings":"created"});}}/>:
      weekly?<><WeeklyReports initialPlan={resumePlan} client={props.client} planActions={props.planActions} refresh={props.refresh} home={()=>showWeekly(false)} jobs={jobs} busy={loading} lock={lock}
        visit={id=>void visit(id,"board")} create={(day,reuse)=>{startWeek(day);create(reuse?"previous":"hwpx");}}/>
        {error&&<div role="alert">{error}</div>}</>:
      <div className="panel-body collection-jobs">
        {!archived&&activeJobs?.some(j=>!j.closed)&&<div className="collection-resume">
          <b>제출 진행 {activeJobs.filter(j=>!j.closed&&(!j.total||j.applied<j.total)).length}건 · 제출 완료 {activeJobs.filter(j=>!j.closed&&j.total>0&&j.applied===j.total).length}건</b>
          <button className="collection-more" onClick={()=>document.querySelector(".collection-task:not([data-closed])")?.scrollIntoView({block:"start"})}>업무 이어보기 ↓</button>
        </div>}
        <h3>{savedFile||props.drafts.mail.current?"취합 요청":jobs?.length?"새 취합 시작":"어떻게 시작할까요?"}</h3>
        <div className="collection-starts">
          {mailbox.enabled&&<button type="button" disabled={loading||mailbox.busy} aria-label={mailLabel} onClick={fromMail}>
            <Icon name="mail" size={22}/><span>{mailLabel}<small>{props.drafts.mail.current?"보낸 메일 서식":works||mailbox.imap?"요청 메일을 고르면 서식과 대상, 회신까지 불러옵니다.":"네이버웍스에 연결해 요청 메일과 회신을 불러옵니다."}</small></span>
          </button>}
          <button type="button" aria-label={startLabel} aria-description="첨부, 기기 또는 업무공간의 HWPX 서식으로 시작" disabled={loading} onClick={()=>{resume(undefined);create("hwpx");}}>
            <Icon name="file" size={22}/><span>{startLabel}
              <small>{savedFile?savedFile.editedTitle||savedFile.manual?.name||"임시 저장됨":attached.length===1?attached[0].name:attached.length?"첨부한 HWPX "+attached.length+"개 중 선택":"서식을 고르면 기관별 작성 링크가 생깁니다."}</small>
            </span>
          </button>
        </div>
        <button className="weekly-open" aria-label="주간업무보고" disabled={loading}
          onClick={()=>{resume(undefined);showWeekly(true);}}>주간업무보고 · 개인부터 기관까지 주간계획 취합·작성<Icon name="right" size={16}/></button>
        {savedFile&&<button type="button" className="collection-more" disabled={loading} onClick={()=>{
          confirmDiscard("new");
        }}>새 취합 요청 만들기</button>}
        {!!jobs?.length&&<button type="button" className="collection-more" disabled={loading}
          onClick={()=>{resume(undefined);create("previous");}}>이전 취합의 명단·서식으로 새로 시작<Icon name="right" size={16}/></button>}
        {error&&<div role="alert">{error} <button className="secondary" onClick={()=>{fail("");reload(n=>n+1);}}>다시 불러오기</button></div>}
        {!jobs&&!error?<p role="status">취합 목록을 불러오는 중…</p>:jobs?.length===0?
          <div className="collection-empty">
            <b>제출 현황과 한 쪽 보고서를 한곳에서 확인하세요.</b>
            <p>제출할 때마다 자동 집계됩니다. AI 분석도 선택할 수 있습니다.</p>
          </div> :jobs&&<div className="collection-archive-head"><h3>{archived?"보관함":"내 취합 업무"}</h3>
          {(archivedCount>0||archived)&&<button className="secondary" disabled={loading} onClick={()=>showArchive(!archived)}>{archived?"내 취합 업무로 돌아가기":"보관함 "+archivedCount}</button>}
        </div>}
        {jobs?.length&&!archived&&!activeJobs?.length?<p>진행 목록이 비어 있습니다. 보관함에서 요청을 다시 볼 수 있습니다.</p>:null}
        {jobs?.filter(job=>!!job.archived===archived).map(job=><div className="collection-task" data-closed={job.closed||undefined} role="group" aria-label={job.title} key={job.id}>
          <div>
            <button className="collection-job" disabled={loading} onClick={()=>void visit(job.id,"board")}>
              <span><strong>{job.closed?"[마감] ":""}{job.title}</strong>
                <small>제출 기한 {job.deadline} · {job.mailPending&&!job.applied?"대상 "+job.total+"곳":job.applied+"/"+job.total+"곳 반영"}</small>
                {job.headline&&<b className="collection-headline">{job.headline}</b>}
              </span>
              <Icon name="right" size={17}/>
            </button>
            {!job.closed&&(job.mailPending?<span className="collection-first-check">회신 확인 전</span>:job.attention>0&&<button className="collection-attention" disabled={loading}
              onClick={()=>void visit(job.id,"attention")}>미반영·보완 {job.attention}곳</button>)}
          </div>
          <button className="collection-more" disabled={loading} onClick={()=>{fail("");askArchive(job);}}>{job.archived?"복원":"보관"}</button>
          <button className="secondary" disabled={loading} onClick={()=>{addresses(false);copy(job);}}>복제</button>
          {job.reportStatus==="ready"&&job.applied>0&&job.reportCount===job.applied?
            <button className="primary" disabled={loading} onClick={()=>void visit(job.id,"report")}><Icon name="report" size={16}/>한 쪽 보고서 열기</button>:
            <button className="secondary" disabled={loading} onClick={()=>void visit(job.id,"board")}>
              {job.reportStatus==="ready"?"보고서 갱신 중":job.reportStatus?reportDelay(job.reportNotice)||reportHint[job.reportStatus]:"현황 보기"}<Icon name="right" size={16}/>
            </button>}
        </div>)}
        <WorksAccount mailbox={mailbox} busy={loading}/>
      </div>}
  </Modal>;
}

// The list can open a report without ever showing the board's outstanding issues.
function reportWarnings(board:Board,mailbox:Mailbox,stale:boolean,held:number){
  if(stale)return "현황 갱신이 지연되어 최신 반영 여부를 확인할 수 없습니다.";
  const {mail,candidates,targets,delayed}=board;
  const works=mailbox.works;
  const disconnected=mail?.provider==="works"&&(mailbox.error||works&&(!works.connected||works.reauth));
  const incomplete=targets.filter(t=>t.status==="review"&&!t.applied).length;
  const notes=[];
  if(mail?.pending)notes.push("미확인 회신 "+mail.pending+"건");
  else if(mail&&(mail.error||!mail.last||disconnected))
    notes.push(mail.last?"마지막 확인 이후 회신 미확인":"메일 회신 미확인");
  if(candidates.length)notes.push("확인할 회신 후보 "+candidates.length+"건");
  if(incomplete)notes.push("보완 필요 "+incomplete+"곳 미반영");
  if(held)notes.push("수정본 보완 필요 "+held+"곳은 이전본 반영 중");
  if(delayed)notes.push("작성 상태 확인 중 "+delayed+"곳");
  return notes.join(" · ");
}

function Dashboard({clone,composer,client,formAgent,editReport,planActions,home,initial,entry,refresh,close,download,read,mailbox}:Props & {clone:()=>void;initial:Board;entry:Entry;home:()=>void;mailbox:Mailbox}){
  const [board,update]=useState(initial);
  const [level,compose]=useState<PlanLevel>();
  const [schedule,setup]=useState(false);
  const results=useRef<HTMLDivElement>(null);
  const [filter,select]=useState<"all"|"attention"|Target["status"]>(entry==="attention"?"attention":entry==="waiting"?"waiting":entry==="review"?"review":"all");
  const [query,search]=useState("");
  const controls=useRef<HTMLDivElement>(null);
  // Reflow can move the first result below the fold while the filter has focus.
  useEffect(()=>{
    function revealResults(){
      const anchor=controls.current;
      const bar=anchor?.nextElementSibling;
      if(!anchor||!bar?.contains(document.activeElement))return;
      const firstRow=bar.nextElementSibling;
      const panel=anchor.parentElement;
      if(firstRow&&panel&&firstRow.getBoundingClientRect().bottom>panel.getBoundingClientRect().bottom)
        anchor.scrollIntoView({block:"start"});
    }
    window.addEventListener("resize",revealResults);
    return ()=>window.removeEventListener("resize",revealResults);
  },[]);
  const [checkOnStart,check]=useState(entry==="created"&&!!initial.mail);
  const [reportMode,setReportMode]=useState<ReportMode|undefined>(entry==="settings"?"start":entry==="analysis"?"instruction":undefined);
  const settings=reportMode==="start";
  const first=useRef(true);
  const [detail,show]=useState("");
  const [preview,open]=useState<Preview>();
  const [repair,prepare]=useState<{target:Target;submission:Submission}>();
  const [error,fail]=useState("");
  const [outdated,changedReport]=useState(false);
  const [stale,warn]=useState(false);
  const [busy,lock]=useState(false);
  const [notice,say]=useState("");
  const [manual,copyByHand]=useState<{text:string;label:string}>();
  const readerChat=useRef<string>(undefined);
  // Cache only a completed document binding. A failed or abandoned request
  // must not strand the next preview on the same promise.
  const bindReader=useAction(async (signal:AbortSignal)=>{
    if(readerChat.current)return readerChat.current;
    const data=await read("/chats?document=true","POST",undefined,undefined,signal);
    signal.throwIfAborted();
    const key=(data as {id?:string})?.id;
    if(!key)throw Error("문서 열람 공간을 만들지 못했습니다.");
    return readerChat.current=key;
  });
  const path="/collections/"+board.id;
  const current=board.targets.find(t=>t.id===detail);
  const review=current&&pending(current);
  useEffect(()=>{
    if(!notice)return;
    const timer=window.setTimeout(()=>say(""),4000);
    return ()=>clearTimeout(timer);
  },[notice]);
  useEffect(()=>{
    if(busy)return;
    let active=true,loading=false;
    async function poll(){
      if(!active||document.hidden||loading)return;
      loading=true;
      try{
        const result=await request(client,path);
        if(active){update(result);warn(false);if(isCurrentReport(result))changedReport(false);}
      }catch{if(active)warn(true);}
      finally{loading=false;}
    }
    const timer=window.setInterval(poll,3000);
    document.addEventListener("visibilitychange",poll);
    return ()=>{active=false;clearInterval(timer);document.removeEventListener("visibilitychange",poll);};
  },[client,path,busy]);

  useEffect(()=>{
    // Read the full board again on entry. A list count cannot identify an edition.
    if(!first.current)return;
    first.current=false;
    if(entry==="attention"||entry==="waiting"||entry==="review")controls.current?.scrollIntoView({block:"start"});
    if(entry==="remind"&&!initial.targets.some(t=>t.status==="waiting")){
      say("현재 재안내할 미제출 기관이 없습니다.");
    }
    if(entry==="compare"){
      const comparison=document.querySelector<HTMLDetailsElement>(".collection-board .report-comparison");
      if(comparison){comparison.open=true;comparison.scrollIntoView({block:"nearest"});}
      else say("최신 보고서와 이전 확정본이 모두 있어야 비교할 수 있습니다.");
    }
    if(entry==="report"){
      if(initial.report?.current&&isCurrentReport(initial))view(reportPreview(initial,initial.report.current));
      else changedReport(true);
    }
  },[entry,initial]);

  function clear(){fail("");say("");changedReport(false);}
  async function copy(kind:"names"|"links"|"contacts"|Target){
    clear();
    const names=kind==="names";
    const text=names?rows.map(t=>t.name).join("\n"):kind==="links"?
      linked.map(t=>t.name+"\t"+url(t)).join("\n"):kind==="contacts"?
      linked.map(t=>[t.name,t.emails?.join("; "),url(t)].join("\t")).join("\n"):url(kind);
    if(!text)return;
    try{
      await navigator.clipboard.writeText(text);
      say(names?rows.length+"곳의 기관명만 복사했습니다.":typeof kind==="string"?
        "링크 "+linked.length+"개를 복사했습니다. 기관별로 해당 링크만 보내세요.":
        kind.name+" 링크를 복사했습니다. "+(board.weekly?"해당 담당자에게 직접 전달하세요.":"해당 기관에 직접 전달하세요."));
    }catch{copyByHand({text,label:names?"기관명":"작성 링크"});}
  }
  const [linkPeriod,setPeriod]=useState(defaults);
  useEffect(()=>setPeriod(defaults),[detail]);
  const [question,ask]=useState<LinkQuestion>();
  type LinkAction="extend"|"retry"|"reissue"|"stop"|"protect";
  function change(t:Target,action:LinkAction,password?:string){
    if(busy)return;
    if(action==="retry"||action==="extend")return applyChange(t,action);
    const label=action==="stop"?"링크 사용 중지":action==="protect"?"암호 링크 발급":url(t)?"링크 재발급":"링크 다시 열기";
    const access=action==="stop"?"":action==="protect"?"새 링크는 설정한 암호가 있어야 입장할 수 있습니다.":
      t.protected?"새 링크에도 기존 암호가 유지됩니다.":"새 링크에는 입장 암호가 없습니다.";
    ask({title:t.name+" · "+label,action:label,
      description:(url(t)?"기존 링크와 게스트 연결은 종료됩니다. ":"")+access+" 작성본과 제출 이력은 유지됩니다.",
      apply:()=>void applyChange(t,action,password)});
  }
  async function applyChange(t:Target,action:LinkAction,password?:string){
    lock(true);clear();
    try{
      const result:Board=await request(client,path+"/"+t.id+"/"+(action==="retry"?"retry":"reissue"),"POST",action==="retry"?undefined:{previous:t.token,stop:action==="stop",extend:action==="extend",days:detail===t.id?linkPeriod.days:7,until:detail===t.id?linkPeriod.until:undefined,password});
      update(result);warn(false);refresh();
      if(action==="extend")say("기존 링크를 연장했습니다.");
      else if(action==="stop")say(t.name+"의 링크 사용을 중지했습니다.");
      else if(result.targets.find(row=>row.id===t.id)?.token)say(t.name+"의 새 링크를 복사해 전달하세요.");
      else fail("작성본을 만들지 못했습니다. 잠시 후 이 기관만 다시 시도하세요.");
    }catch(e){fail(message(e));}
    finally{lock(false);}
  }
  async function draft(t:Target){
    if(!t.doc||!t.team||!client.openPanel||busy)return;
    const clickedAt=performance.now();
    lock(true);clear();
    try{
      const group=await request(client,"/"+t.team+"?focus="+t.doc);
      const doc=group.docs.find((d:PanelTarget["doc"])=>d.id===t.doc);
      if(!doc||!group.panel||!group.live||group.role!=="owner")throw Error("공동편집 연결과 관리 권한을 확인하세요.");
      await client.openPanel({...group.panel,doc,team:t.team,owner:true,allowPrint:true},clickedAt);
      close();
    }catch(e){fail(message(e));}
    finally{lock(false);}
  }
  async function mailAction(suffix:string,body?:object){
    if(busy)throw Error("진행 중인 작업이 끝나면 다시 시도하세요.");
    lock(true);clear();
    try{
      const result:Board=await request(client,path+suffix,"POST",body);
      update(result);warn(false);refresh();
      if(suffix.endsWith("/draft"))say(result.weekly?"공동 작성본에 복사했습니다. ‘작성본 보기’에서 고친 뒤 수정 제출하세요.":
        "메일 제출본을 작성본에 적용했습니다. 같은 링크에서 보완 후 수정 제출하세요.");
      return result;
    }finally{lock(false);}
  }
  const scanning=useRef(false);
  useEffect(()=>{
    if(!checkOnStart||scanning.current)return;
    scanning.current=true;
    void mailAction("/check").catch(()=>fail("이전 회신을 불러오지 못했습니다. 메일 확인을 다시 눌러 주세요."))
      .finally(()=>check(false));
  },[checkOnStart]);
  function showReport(mode?:ReportMode){
    setReportMode(mode);
    if(!mode&&settings&&initial.mail)check(true);
  }
  async function viewReport(item:Preview){
    if(!isCurrentReport(board)||item.source!==board.report?.current?.source){view(item);return;}
    lock(true);clear();
    try{
      const fresh:Board=await request(client,path);
      update(fresh);warn(false);
      if(fresh.report?.current&&isCurrentReport(fresh))view(reportPreview(fresh,fresh.report.current));
      else changedReport(true);
    }catch{warn(true);}
    finally{lock(false);}
  }
  function view(item:Preview){
    open(item);
  }
  async function save(item:Preview){
    const owner=item.job?"/collections/"+item.job:path;
    download(await request(client,owner+"/files/"+item.source+"/download"),item.filename);
  }
  async function identified(source:string,mode:string){
    const blob=await request(client,path+"/compilation/"+source+"/"+mode+"/download");
    download(blob,board.title+(mode==="index"?"_기관목차":"_기관구분")+"_전체취합본.hwpx");
  }
  async function bundle(source:string){
    const blob=await request(client,path+"/report/"+source+"/download");
    download(blob,board.title+"_보고서 포함 전체취합본.hwpx");
  }
  function link(t:Target){
    if(board.closed)return null;
    if(!t.doc)return <button className="secondary" disabled={busy} onClick={()=>void change(t,"retry")}>생성 재시도</button>;
    if(!url(t))return <button className="secondary" disabled={busy} onClick={()=>void change(t,"reissue")}>링크 재발급</button>;
    return <button className="secondary" disabled={busy} onClick={()=>void copy(t)}><Icon name="copy" size={15}/>링크 복사</button>;
  }
  function primary(t:Target){
    if(t.status==="review")return <button className="secondary" disabled={busy}
      onClick={()=>{clear();show(t.id);}}>보완 확인</button>;
    const s=applied(t);
    return s?<button className="secondary" disabled={busy} onClick={()=>view(submitted(t,s))}>제출본 열기</button>:
      t.status==="editing"?<button className="secondary" disabled={busy} onClick={()=>void draft(t)}>작성본 보기</button>:link(t);
  }
  const unchecked=!!board.mail&&!board.mail.last;
  const loadingMail=unchecked&&!board.applied&&(settings||checkOnStart||board.mail?.checking);
  const statusLabel=(status:Target["status"])=>unchecked&&status==="waiting"?"회신 미확인":statuses[status];
  const attention=board.targets.filter(t=>!t.applied||t.status==="review");
  const group=filter==="attention"?attention:board.targets.filter(t=>filter==="all"||t.status===filter);
  const term=agency(query).toLowerCase();
  const rows=term?group.filter(t=>agency(t.name).toLowerCase().includes(term)):group;
  const linked=rows.filter(url);
  const all=filter==="all"&&!term;
  function choose(next:typeof filter){
    say("");select(next);
    if(next==="all")search("");
    // The result count changes the available scroll range.
    requestAnimationFrame(()=>controls.current?.scrollIntoView({block:"start"}));
  }
  const held=attention.filter(t=>t.applied);
  // Polling may replace the applied receipt while its immutable file is still open.
  const receipt=preview?.receipt;
  const owner=receipt&&board.targets.find(t=>t.id===receipt.target);
  const version=owner?.history.find(s=>s.id===receipt?.id&&s.source===preview?.source);
  const label=receipt&&(stale||!owner||!version?"반영 상태 확인 중":submissionLabel(owner,version));
  const viewed=preview?.report&&preview.source===board.report?.current?.source;
  const historical=preview?.report&&board.report?.confirmed.some(file=>file.source===preview.source);
  const latest=preview?.report&&board.report?.current&&isCurrentReport(board)?board.report.current:undefined;
  const readingCurrent=viewed&&latest;
  const warning=readingCurrent&&reportWarnings(board,mailbox,stale,held.length);
  const period=readingCurrent&&periodNotice(board.title,readingCurrent.time);
  const missing=board.targets.filter(t=>!t.doc).length;
  const useMail=mailbox.works?.available&&board.targets.some(t=>t.emails?.length);
  const alerts=<>
    {error&&<div role="alert">{error}</div>}
    {notice&&<div className="collection-notice" role="status">{notice}</div>}
    {!stale&&board.delayed>0&&<div role="alert">{board.delayed}곳의 작성 상태를 확인 중입니다. 제출 이력은 그대로 유지됩니다.</div>}
    {stale&&<div role="alert">갱신이 지연되어 마지막으로 확인한 현황을 표시합니다. 자동으로 다시 시도합니다.</div>}
  </>;
  const outputs=<>
    {board.weekly&&<WeeklyComparison board={board} client={client} view={view} stale={stale} busy={busy}/>}
    {(!loadingMail||settings)&&<div className="collection-results">
      <CollectionReport question={entry==="analysis"?composer?.text:undefined} editCopy={editReport?async item=>{
        const data=await request(client,path+"/files/"+item.source+"/download");
        await editReport(new File([data],board.title+"_종합보고서_사본.hwpx"));
      }:undefined} dialog={reportMode} show={showReport} board={board} busy={busy} act={mailAction} view={viewReport} save={save} bundle={bundle}/>
      <Aggregate board={board} identified={identified} busy={busy} act={mailAction} view={view} save={save}/>
    </div>}
  </>;
  if(level&&planActions&&board.weekly)return <DepartmentPlan level={level} client={client} actions={planActions}
    job={board.id} editions={JSON.stringify(board.targets.map(t=>[t.id,t.applied,applied(t)?.source,t.review]))}
    setup={schedule} home={()=>{setup(false);compose(undefined);}} busy={busy} lock={lock} refresh={refresh}/>;
  return <div className="panel-body collection-board">
    <div className="collection-overview">
      <Back home={home} disabled={busy}/>
      <div><h3>{board.title}</h3><span>{!board.weekly&&<>취합 번호 {board.id} · </>}제출 기한 {board.deadline}{board.weekly&&" "+board.weekly.time+" · 주간업무보고"}</span></div>
      {loadingMail?<strong>대상 {board.total}곳</strong>:<div><b className="collection-total">{board.applied}/{board.total}</b> {board.weekly?"제출 반영":"기관 제출 반영"}</div>}
    </div>
    {!board.closed&&!board.weekly&&<IntakeControls key={board.id} client={client} job={board.id} title={board.title} targets={board.targets}/>}
    <progress value={loadingMail?undefined:board.applied} max={board.total} aria-label={loadingMail?"회신 확인":"반영 기관 수"}/>
    {!board.weekly&&<CollectionBatch client={client} board={board} visible={rows} clone={clone} busy={busy||stale}
      formAgent={formAgent} lock={lock} download={download} inspect={t=>{clear();show(t.id);}}/>}
    {board.closed&&<div className="collection-notice" role="status">취합 마감 · {hhmm.format(board.closed.time*1000)} 기준 · 제출과 회신 확인이 중지됐습니다.</div>}
    {held.length>0&&<div className="collection-held" role="status">
      <b>보완 필요 · 이전본 반영 중 {held.length}곳</b>
      <span>{held.map(t=>t.name).join(", ")}</span>
      <button className="secondary" onClick={()=>{clear();if(held.length===1)show(held[0].id);else{search("");choose("review");}}}>
        {held.length===1?"보완 위치 보기":"보완 기관 보기"}</button>
    </div>}
    {outdated&&!isCurrentReport(board)&&<div role="status" className="collection-notice">반영 자료가 바뀌어 이전 보고서를 열지 않았습니다. 아래에서 갱신 상태를 확인하세요.</div>}
    {board.weekly&&<div className="weekly-board">
      {board.applied>0&&planActions&&<DepartmentStart busy={busy} open={compose} preferred={board.weekly.level}/>}
      <div className="weekly-line">
        {board.applied===0&&!board.closed&&<strong>각 담당자에게 전용 작성 링크를 전달하세요.</strong>}
        {planActions&&!board.closed&&<button type="button" className="collection-more" disabled={busy}
          onClick={()=>{setup(true);compose(board.weekly?.level??"department");}}>
          <Icon name="clock" size={15}/>주간계획 자동 작성 예약</button>}
        {board.applied>0&&<button type="button" className="collection-more" onClick={()=>results.current?.scrollIntoView({block:"start"})}>
          지난주 대조·보고서·전체취합본 ↓</button>}
      </div>
    </div>}
    {!board.weekly&&outputs}
    {!loadingMail&&<>
      <NumericAudit board={board} view={view} busy={busy}/>
      <section className="collection-next" aria-label="지금 할 일">
        <div className="collection-tools">
          {board.closed?<strong>마감 결과 보관 중</strong>:unchecked?<strong>메일 회신 확인 중</strong>:
            <div className="collection-counts" aria-label="기관별 조치">
              {(["waiting","editing","review"] as const).map(status=>{
                const n=board.targets.filter(t=>t.status===status).length;
                return n?<button key={status} onClick={()=>{search("");choose(status);}}>{statuses[status]} <b>{n}곳</b></button>:null;
              })}
              {!attention.length&&<strong>{board.candidates.length?"반영할 회신을 확인하세요.":board.weekly?"모두 제출했습니다. 주간계획을 검토하세요.":"모든 기관 반영 · 최종 결과를 검토하세요."}</strong>}
            </div>}
          {(board.applied>0||entry==="closing")&&<Closing board={board} busy={busy||stale} initial={entry==="closing"} act={mailAction}/>}
        </div>
        {!board.closed&&<>
          <Dispatch client={client} board={board} remind={entry==="remind"&&board.targets.some(t=>t.status==="waiting")} mailbox={mailbox} busy={busy||stale}/>
          <MailBox initialCheck={checkOnStart} mailbox={mailbox} client={client} board={board} busy={busy} act={mailAction} preview={view}/>
        </>}
      </section>
    </>}
    {!current&&alerts}
    {loadingMail?<div role="status" className="collection-loading">
      {settings?"보고서 작성 방식을 확인한 뒤 기존 회신을 불러옵니다.":"기존 회신 확인 중… 이미 도착한 메일을 기관별로 정리하고 있습니다."}
    </div>:<>
    {missing>0&&<div role="alert">{missing}곳에 작성 링크가 없습니다. 해당 기관에서 생성 재시도 또는 링크 재발급을 선택하세요.</div>}
    <div ref={controls} aria-hidden="true"/>
    <div className="collection-controls">
      <div className="collection-filter" role="group" aria-label="제출 상태 필터">
        <button aria-pressed={filter==="all"} onClick={()=>choose("all")}>전체 {board.total}</button>
        <button className="collection-attention" aria-pressed={filter==="attention"} onClick={()=>choose("attention")}>
          {unchecked?"회신 미확인·보완":"미반영·보완"} {attention.length}곳</button>
        <select aria-label="상태별 보기" value={filter==="all"||filter==="attention"?"":filter}
          onChange={e=>choose(e.target.value as Target["status"])}>
          <option value="" disabled>상태별 보기</option>
          {(Object.keys(statuses) as Target["status"][]).map(status=><option key={status} value={status}>
            {statusLabel(status)} {board.targets.filter(t=>t.status===status).length}</option>)}
        </select>
        {filter==="attention"&&<small>{(["waiting","editing","review"] as const).flatMap(status=>{
          const count=attention.filter(t=>t.status===status).length;
          return count?[statusLabel(status)+" "+count+"곳"]:[];
        }).join(" · ")}</small>}
      </div>
      <div className="collection-search">
        <input type="search" aria-label="기관명 검색" placeholder={board.weekly?"담당자·부서 검색":"기관명 검색"} value={query}
          onChange={e=>{say("");search(e.target.value);}}/>
        <span role="status">{rows.length}곳</span>
      </div>
      {!board.closed&&<details className="collection-links" open={!board.mail&&!useMail}
        onToggle={e=>{if(board.mail&&e.currentTarget.open)controls.current?.scrollIntoView({block:"start"});}}>
        <summary>{board.weekly?"명단 · 작성 링크 복사":"기관명 · 작성 링크 복사"}</summary>
        <p className="collection-guide">{board.mail?"메일 회신은 다시 받을 필요가 없습니다. ":""}{board.weekly?"암호가 없는 링크는 아는 사람 누구나 제출할 수 있습니다. 상세에서 암호 설정·링크 중지가 가능합니다.":"기관 상세에서 암호 설정·링크 재발급·사용 중지가 가능합니다. 각 기관에 해당 링크만 직접 보내세요."}</p>
        <div className="collection-copy">
          <button className="secondary" disabled={busy||!rows.length} onClick={()=>void copy("names")}>{board.weekly?"명단 복사":"기관명 복사"}</button>
          {linked.some(t=>t.emails?.length)&&<button className="secondary" disabled={busy} onClick={()=>void copy("contacts")}>기관명·메일·링크 복사</button>}
          <button className={board.mail||board.applied||useMail?"secondary":"primary"} disabled={busy||!linked.length} onClick={()=>void copy("links")}><Icon name="copy" size={15}/>
            {all&&!missing?"전체 링크 복사":linked.length+"곳 링크 복사"}</button>
        </div>
      </details>}
      {!board.weekly&&!!rows.length&&<div className="intake-row intake-head"><b>담당자</b><b>상태</b><b>제출 링크</b><b>합본 반영</b></div>}
      {board.weekly&&<div className="collection-heading" aria-hidden="true"><span>담당자·부서</span><span>상태</span><span>최근 제출 · 한국시간</span><span>자료 및 링크</span></div>}
    </div>
    {!rows.length&&<p className="collection-no-rows">{term?"조건에 맞는 기관이 없습니다.":"이 상태의 기관이 없습니다."}
      <button className="collection-more" onClick={()=>choose("all")}>전체 기관 보기</button></p>}
    {rows.map(t=>{
      const used=applied(t),latest=pending(t)??used;
      const candidates=board.candidates?.filter(c=>c.target===t.id).length;
      if(!board.weekly)return <div className="intake-row" key={t.id}>
        <strong>{t.name}<small>{latest?when(latest):""}{t.protected?" · 암호 필요":""}{candidates?" · 후보 "+candidates:""}</small></strong>
        <span>{statusLabel(t.status)}{t.revising?" · 수정 중":""}</span>
        <div>{url(t)&&!board.closed&&<a href={url(t)} target="_blank" rel="noopener noreferrer" title="실제 제출 링크를 새 창에서 엽니다">제출 화면</a>} {link(t)}
        <button className="collection-more target-detail" disabled={busy} onClick={()=>{clear();show(t.id);}}>상세</button></div>
        <div>{used?"v"+used.number:"대기"}<details><summary>더보기</summary>
          {used&&<button className="secondary" onClick={()=>save(submitted(t,used)).catch(()=>fail("원본을 받지 못했습니다."))}>원본 저장</button>}
          {used&&<button className="secondary" onClick={()=>view(submitted(t,used))}>제출본 열기</button>}
          {!board.closed&&url(t)&&<>{t.emails?.map(address=><a key={address} href={"mailto:"+encodeURIComponent(address)+"?subject="+encodeURIComponent(board.title)+"&body="+encodeURIComponent(t.name+" 제출 링크 "+url(t))}>메일 작성 · {address}</a>)}
            <button className="secondary" disabled={busy} onClick={()=>change(t,"stop")}>링크 회수</button></>}
          {!used&&t.status==="editing"&&primary(t)}{t.status==="review"&&primary(t)}
          <button className="secondary" onClick={()=>show(t.id)}>암호·제출 이력</button>
        </details></div>
      </div>;
      return <div className="collection-row" key={t.id}>
      <strong>{t.name}{latest&&<small>{channels(latest)}</small>}
        {t.doc&&!t.token&&<small>링크 중지됨</small>}{t.protected&&<small>암호 필요</small>}
        {!!candidates&&<small>확인할 후보 {candidates}건</small>}</strong>
      <span className="collection-state" data-status={t.status}>
        {statusLabel(t.status)}{t.status==="review"?(used&&" · 이전본 반영 중"):(t.revising&&" · 수정 중")}
      </span>
      <span className="collection-when">{latest?when(latest):"—"}</span>
      <div>{primary(t)}<button className="collection-more target-detail" disabled={busy} onClick={()=>{clear();show(t.id);}}>상세<Icon name="right" size={14}/></button></div>
    </div>;})}
    </>}
    {board.weekly&&<div ref={results}>{outputs}</div>}
    {question&&<CollectionLinkDialog question={question} busy={busy} close={()=>ask(undefined)}/>}
    {current&&<Modal title={current.name} variant="collection collection-detail" closeLabel="상세 닫기" close={()=>{if(!busy){show("");clear();}}}>
      <div className="panel-body">
        {review&&<Review target={current} item={review} link={url(current)} busy={busy} act={mailAction} view={view}
          accepted={()=>say(current.name+"의 보완본을 정상 처리해 반영했습니다.")}/>}
        <h3>공동 작성본</h3>
        <p>{board.closed?"마감 후에는 작성본을 고쳐도 추가 제출할 수 없습니다.":"작성 중인 변경은 제출한 뒤에만 현황에 반영됩니다."}</p>
        <div className="collection-detail-actions">
          {current.doc&&<button className="secondary" disabled={busy} onClick={()=>void draft(current)}>작성본 보기</button>}
          {link(current)}
          {!board.closed&&url(current)&&<button className="collection-more" disabled={busy} onClick={()=>void change(current,"reissue")}>링크 재발급</button>}
        </div>
        {!board.closed&&current.doc&&<details key={current.token??current.id}>
          <summary>링크 관리 · {current.token?current.protected?"암호 필요":"링크를 아는 누구나 작성·제출 가능":"만료 또는 중지"}{current.token&&!board.weekly?" · "+expiryText(current.expires):""}</summary>
          {!board.weekly&&<>
            <Period value={linkPeriod} onChange={setPeriod}/>
            <small>새 링크는 기본 7일간 유효합니다. 제출 기한과 별도로 관리됩니다.</small>
            {current.token&&current.expires&&<button className="secondary" disabled={busy||linkPeriod.until===0} onClick={()=>void change(current,"extend")}>기존 링크 연장</button>}
          </>}
          <form onSubmit={e=>{
            e.preventDefault();
            const input=e.currentTarget.elements.namedItem("linkPassword") as HTMLInputElement;
            void change(current,"protect",input.value);
            input.value="";
          }}>
            <label>새 암호 <input type="password" name="linkPassword" autoComplete="new-password" minLength={6} maxLength={64} required placeholder="6~64자"/></label>
            <button className="secondary" disabled={busy}>암호 설정 후 새 링크 발급</button>
          </form>
          {current.token&&<button className="collection-more stop-link" disabled={busy} onClick={()=>void change(current,"stop")}>링크 사용 중지</button>}
        </details>}
        {alerts}
        <h3>제출 이력 <small>한국시간</small></h3>
        {!current.history.length&&<p>아직 제출하지 않았습니다.</p>}
        {current.history.map(s=>{
          const active=s.id===current.applied;
          const title=submissionLabel(current,s);
          return <div className="collection-submission" key={s.id} data-current={active}>
            <span><b>{title} · {edition(s)}{s.overridden&&" · 정상 처리"}</b><small>{when(s)} · {channels(s)}</small>
              {s.mailTime&&s.number>0?<small>메일 발송 {hhmm.format(s.mailTime*1000)}</small>:null}
              {s.senders.map(sender=><small key={sender}>{sender}</small>)}
            </span>
            {!board.closed&&(s.channels.includes("mail")||board.weekly&&active&&s.channels.includes("weekly"))&&current.draft&&s.state!=="candidate"&&s.state!=="ignored"&&
              <button className="secondary" disabled={busy} onClick={()=>{clear();prepare({target:current,submission:s});}}>{s.channels.includes("weekly")?"공동 작성본으로 수정":"작성본으로 보완"}</button>}
            <button className="secondary" onClick={()=>view(submitted(current,s))}>열기</button>
            {!!s.issues?.length&&s.id!==current.review&&<details className="collection-history-issues">
              <summary>접수 당시 보완 항목 {s.issues.length}건</summary><Issues items={s.issues}/>
            </details>}
            {s.difference&&<details className="version-diff"><summary>현재 반영본과 비교</summary>
              <DiffSummary result={s.difference}/></details>}
          </div>;
        })}
      </div>
    </Modal>}
    {repair&&<MailDraft {...repair} act={mailAction} preview={view} busy={busy} live={()=>void draft(repair.target)}
      close={()=>prepare(undefined)}/>}
    {preview&&<Reader key={preview.source} label={label} client={client} chat={bindReader} save={save} close={()=>open(undefined)}
      item={readingCurrent?{...preview,report:reportPreview(board,readingCurrent).report}:preview}
      review={!board.closed&&readingCurrent&&!readingCurrent.confirmed&&!reportMode&&!stale&&!busy?()=>{
        open(undefined);showReport("review");
      }:undefined}>
      {(warning||period)&&<div className="collection-reader-warning" role="status">
        <span>{[warning,period].filter(Boolean).join(" · ")}</span>
        {warning&&!reportMode&&<button className="secondary" onClick={()=>open(undefined)}>현황 확인</button>}
      </div>}
      {viewed&&<ReportComparison board={board} view={view}/>}
      {preview.report&&(!viewed||!latest)&&
        <div className="collection-old-report" role="status">
          <span>{historical?"이전 확정본":"이전 버전 또는 검토 중인 초안"}을 보고 있습니다.
            {stale?" 최신 상태를 확인하지 못했습니다.":!latest&&" 현황판에서 갱신 상태를 확인하세요."}</span>
          {!stale&&latest&&
            <button className="secondary" disabled={busy} onClick={()=>void viewReport(reportPreview(board,latest))}>최신 보고서 열기</button>}
        </div>}
    </Reader>}
    {manual&&<Modal title={manual.label+" 직접 복사"} variant="collection" close={()=>copyByHand(undefined)}>
      <div className="panel-body">
        <p>브라우저가 복사를 허용하지 않았습니다. 선택된 내용을 직접 복사하세요.</p>
        <textarea aria-label={manual.label} data-initial-focus readOnly rows={5} value={manual.text} onFocus={e=>e.target.select()}/>
      </div>
    </Modal>}
  </div>;
}

function Reader({client,chat,item,save,close,children,label,review}:Pick<Props,"client"|"close">&{
  children:React.ReactNode;label?:string;chat:(signal:AbortSignal)=>Promise<string>;item:Preview;save:(item:Preview)=>Promise<void>;review?:()=>void;
}){
  const {source,filename:name,title,time,issues,compilation}=item;
  const kind=item.report?"한 쪽 보고서":compilation?"전체취합본":"제출본";
  const scope=item.report||compilation;
  const frame=useRef<HTMLIFrameElement>(null);
  const sheet=useRef<HTMLDivElement>(null);
  const [large,enlarge]=useState(false);
  const [attempt,retry]=useState(0);
  // Onedit fits the page to its viewport width. Scale the viewer, never the document.
  useEffect(()=>{
    const box=sheet.current,editor=frame.current;
    if(!box||!editor||large)return;
    const observer=new ResizeObserver(([{contentRect:{width,height}}])=>{
      box.style.setProperty("--sheet-scale",String(Math.min(width/editor.offsetWidth,height/editor.offsetHeight)));
    });
    observer.observe(box);
    return ()=>observer.disconnect();
  },[large,attempt]);
  const [issue,report]=useState("");
  const {ready,error,fail}=useReadOnlyDocument(client,chat,source,name,attempt,frame);
  async function download(){
    report("");
    try{await save(item);}
    catch(e){report(message(e));}
  }
  const heading=label?title+" · "+label:title;
  const info=<span>읽기 전용{scope?" · "+scope:time?" · "+hhmm.format(time*1000)+" 제출":""}</span>;
  const saveButton=<button className="secondary" onClick={()=>void download()}><Icon name="download" size={16}/>HWPX 다운로드</button>;
  const navigation=item.report&&<div className="collection-reader-bar">
    <div><h2>{heading}</h2>{info}</div>
    <button className="primary" disabled={!ready||!!error} onClick={()=>enlarge(!large)}>{large?"한 쪽 전체":"크게 읽기"}</button>
    {review&&<button className="secondary" aria-haspopup="dialog" onClick={review}>수정·확정</button>}
    {saveButton}
  </div>;
  const viewer=!error&&<iframe key={attempt} ref={frame} title={"온편집 "+kind} data-ready={ready&&!error} referrerPolicy="no-referrer"
    sandbox="allow-scripts allow-same-origin" allow="clipboard-read 'none'; clipboard-write 'none'"/>;
  return <Modal title={heading} navigation={navigation} variant={item.report?"collection-reader is-report":"collection-reader"}
    close={close} closeLabel={item.report?"보고서 닫기":kind+" 닫기"}>
    {!item.report&&<div className="collection-tools">{info}{saveButton}</div>}
    {children}
    {!!issues?.length&&<details className="collection-reader-issues" open>
      <summary>접수 당시 보완 위치 {issues.length}건</summary><Issues items={issues}/>
    </details>}
    {issue&&<div role="alert">{issue}</div>}
    {error?<div role="alert">{error} 원본 HWPX를 내려받아 확인할 수 있습니다.{" "}
      <button className="secondary" onClick={()=>{fail("");retry(n=>n+1);}}>다시 열기</button>
    </div>:
      !ready&&<div role="status" className="document-opening">온편집에서 문서를 여는 중…</div>}
    {item.report?<div ref={sheet} className="collection-sheet" data-fit={!large}>{viewer}</div>:viewer}
  </Modal>;
}
