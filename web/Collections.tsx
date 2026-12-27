import {useEffect,useRef,useState} from "react";
import {Icon,Modal} from "./ui";
import {request,type PanelTarget,type TeamClient} from "./Teams";
import {Editor,explain} from "./onedit";
import {Back,Create} from "./CollectionCreate";
import type {Space} from "./workspace";
import {DiffSummary,type Difference} from "./Versions";
import {MailBox,MailDraft,agency,applied,channels,edition,submissionLabel,failure as message,submitted,
  type Candidate,type MailInfo,type Preview} from "./CollectionMail";
import {WorksAccount,useMailbox,type Mailbox,type Provider} from "./WorksMail";
import {Issues,type Issue} from "./CollectionIssues";
import {Aggregate,Review,type Compilation} from "./CollectionReview";
import {CollectionReport,isCurrentReport,reportPreview,ReportComparison,type Report} from "./CollectionReport";
import "./collections.css";

type Summary={id:string;title:string;deadline:string;total:number;applied:number};
export type Submission={id:string;source:string;number:number;time:number;mailTime:number|null;channels:string[];senders:string[];
  state:"applied"|"previous"|"candidate"|"ignored"|"review";difference:Difference|null;issues?:Issue[];overridden?:boolean};
const statuses={waiting:"미제출",editing:"작성 중",review:"보완 필요",submitted:"반영 완료"};
export type Target={applied:string|null;draft:string|null;stamp:string;opened:boolean;dirty:boolean;id:string;name:string;team:string|null;doc:string|null;token:string|null;
  status:keyof typeof statuses;revising:boolean;history:Submission[];review:string|null;request:string};
export type Board=Summary & {targets:Target[];delayed:number;mail:MailInfo|null;candidates:Candidate[];compilation:Compilation|null;report:Report|null};
export type Props={client:TeamClient;close:()=>void;refresh:()=>void;spaces?:Space[];
  read:(path:string,method:string,body?:unknown)=>Promise<unknown>;download:(blob:Blob,name:string)=>void};

const hhmm=new Intl.DateTimeFormat("ko-KR",{timeZone:"Asia/Seoul",month:"numeric",day:"numeric",
  hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23"});
const when=(s:Submission)=>hhmm.format(s.time*1000);
const url=(t:Target)=>t.doc&&t.token?location.origin+"/#join="+t.doc+"."+t.token:"";
const pending=(t:Target)=>t.review?t.history.find(s=>s.id===t.review):undefined;

type Job=Summary & {reportStatus:Report["status"]|null;reportCount:number;attention:number};
type Start="hwpx"|Provider;
type Entry="board"|"report"|"attention"|"created"|"settings";
const reportHint={waiting:"첫 제출 대기",pending:"보고서 갱신 중",failed:"보고서 갱신 실패",review:"보고서 검토 필요",ready:"한 쪽 보고서 열기"};

export function Collections(props:Props){
  const [jobs,list]=useState<Job[]>();
  const mailbox=useMailbox(props.client);
  const [screen,open]=useState<{board:Board;entry:Entry}>();
  const [creating,create]=useState<Start>();
  const [error,fail]=useState("");
  const [loading,lock]=useState(false);
  const [retry,reload]=useState(0);
  const home=()=>{list(undefined);open(undefined);create(undefined);fail("");};
  useEffect(()=>{
    if(creating||screen)return;
    let active=true,fetching=false;
    async function refresh(){
      if(fetching||document.hidden)return;
      fetching=true;
      try{
        const items=await request(props.client,"/collections");
        if(active){list(items);fail("");}
      }catch(e){if(active)fail(message(e));}
      finally{fetching=false;}
    }
    void refresh();
    const timer=window.setInterval(refresh,5000);
    document.addEventListener("visibilitychange",refresh);
    return ()=>{active=false;clearInterval(timer);document.removeEventListener("visibilitychange",refresh);};
  },[props.client,creating,screen,retry]);

  async function visit(id:string,entry:Entry){
    lock(true);fail("");
    try{open({board:await request(props.client,"/collections/"+id),entry});}
    catch(e){fail(message(e));}
    finally{lock(false);}
  }
  const works=mailbox.works?.connected&&!mailbox.works.reauth;
  const fromMail=works||mailbox.imap;
  return <Modal title="자료 취합" variant={"collection"+(screen?" is-board":creating?"":" is-jobs")} close={()=>{if(!loading)props.close();}}>
    {screen?<Dashboard {...props} mailbox={mailbox} initial={screen.board} entry={screen.entry} home={home}/>:
      creating?<Create {...props} initialProvider={creating==="hwpx"?undefined:creating} mailbox={mailbox}
        busy={loading} lock={lock} home={home} done={(board,ai)=>{props.refresh();open({board,entry:ai?"settings":"created"});}}/>:
      <div className="panel-body collection-jobs">
        <div className="collection-starts">
          <button type="button" aria-label="새 취합" aria-description="기기나 업무공간의 HWPX 서식으로 시작" disabled={loading} onClick={()=>create("hwpx")}>
            <Icon name="file" size={22}/><span>새 취합 · HWPX로 시작<small>기기나 업무공간에서 서식 선택</small></span>
          </button>
          {fromMail&&<button type="button" disabled={loading||!!works&&mailbox.busy} aria-label="보낸 메일로 시작"
            onClick={()=>create(works?"works":"imap")}>
            <Icon name="mail" size={22}/><span>보낸 메일로 시작<small>서식과 대상을 불러오고 회신 확인</small></span>
          </button>}
        </div>
        {(!jobs?.length||!fromMail)&&<WorksAccount mailbox={mailbox} busy={loading}/>}
        {error&&<div role="alert">{error} <button className="secondary" onClick={()=>{fail("");reload(n=>n+1);}}>다시 불러오기</button></div>}
        {!jobs&&!error?<p role="status">취합 목록을 불러오는 중…</p>:jobs?.length===0?
          <div className="collection-empty">
            <b>{fromMail?"이미 요청 메일을 보냈나요?":mailbox.works?.available?"이미 받은 회신도 모을 수 있습니다.":"한글 서식 한 개로 시작하세요."}</b>
            {fromMail?<p>‘보낸 메일로 시작’에서 요청 메일을 고르면 기존 회신과 새 회신을 함께 확인합니다.</p>:
              mailbox.works?.available&&<p>네이버웍스에 연결하고 보낸 요청 메일을 고르면 서식과 대상 기관을 불러옵니다.</p>}
            <p>새로 요청할 때는 HWPX 서식을 선택하세요. 취합을 시작하면 기관별 작성 링크가 생깁니다. 각 기관에 해당 링크만 직접 보내세요.</p>
          </div>:jobs&&<h3>내 취합 업무</h3>}
        {jobs?.map(job=><div className="collection-task" role="group" aria-label={job.title} key={job.id}>
          <div>
            <button className="collection-job" disabled={loading} onClick={()=>void visit(job.id,"board")}>
              <span><strong>{job.title}</strong><small>제출 기한 {job.deadline} · {job.applied}/{job.total}곳 반영</small></span>
              <Icon name="right" size={17}/>
            </button>
            {job.attention>0&&<button className="collection-attention" disabled={loading}
              onClick={()=>void visit(job.id,"attention")}>미반영·보완 {job.attention}곳</button>}
          </div>
          {job.reportStatus==="ready"&&job.applied>0&&job.reportCount===job.applied?
            <button className="primary" disabled={loading} onClick={()=>void visit(job.id,"report")}><Icon name="report" size={16}/>한 쪽 보고서 열기</button>:
            <button className="secondary" disabled={loading} onClick={()=>void visit(job.id,"board")}>
              {job.reportStatus==="ready"?"보고서 갱신 중":job.reportStatus?reportHint[job.reportStatus]:"현황 보기"}<Icon name="right" size={16}/>
            </button>}
        </div>)}
        {!!jobs?.length&&fromMail&&<WorksAccount mailbox={mailbox} busy={loading}/>}
      </div>}
  </Modal>;
}

function Dashboard({client,home,initial,entry,refresh,close,download,read,mailbox}:Props & {initial:Board;entry:Entry;home:()=>void;mailbox:Mailbox}){
  const [board,update]=useState(initial);
  const [filter,select]=useState<"all"|"attention"|Target["status"]>(entry==="attention"?"attention":"all");
  const [query,search]=useState("");
  const controls=useRef<HTMLDivElement>(null);
  const [checkOnStart,check]=useState(entry==="created"&&!!initial.mail);
  const [settings,configure]=useState(entry==="settings");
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
  const chat=useRef<Promise<string>|undefined>(undefined);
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
    if(entry==="attention")controls.current?.scrollIntoView({block:"start"});
    if(entry==="report"){
      if(initial.report?.current&&isCurrentReport(initial))view(reportPreview(initial,initial.report.current));
      else changedReport(true);
    }
  },[entry,initial]);

  function clear(){fail("");say("");changedReport(false);}
  async function copy(kind:"names"|"links"|Target){
    clear();
    const names=kind==="names";
    const text=names?rows.map(t=>t.name).join("\n"):kind==="links"?
      linked.map(t=>t.name+"\t"+url(t)).join("\n"):url(kind);
    if(!text)return;
    try{
      await navigator.clipboard.writeText(text);
      say(names?rows.length+"곳의 기관명만 복사했습니다.":kind==="links"?
        "링크 "+linked.length+"개를 복사했습니다. 기관별로 해당 링크만 보내세요.":
        kind.name+" 링크를 복사했습니다. 해당 기관에 직접 전달하세요.");
    }catch{copyByHand({text,label:names?"기관명":"작성 링크"});}
  }
  async function change(t:Target,action:"retry"|"reissue"){
    if(busy)return;
    if(action==="reissue"&&!confirm(t.name+"의 링크를 재발급할까요? 기존 링크와 게스트 연결은 종료됩니다. 작성본과 제출 이력은 유지됩니다."))return;
    lock(true);clear();
    try{
      const result:Board=await request(client,path+"/"+t.id+"/"+action,"POST",action==="reissue"?{previous:t.token}:undefined);
      update(result);warn(false);refresh();
      if(result.targets.find(row=>row.id===t.id)?.token)say(t.name+"의 새 링크를 복사해 전달하세요.");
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
      if(suffix.endsWith("/draft"))say("메일 제출본을 작성본에 적용했습니다. 같은 링크에서 보완 후 수정 제출하세요.");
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
  function settingsClosed(){
    if(!settings)return;
    configure(false);
    if(initial.mail)check(true);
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
    // Use a document-only owner binding. Never attach the submission to the active conversation.
    chat.current??=read("/chats?document=true","POST").then(data=>(data as {id:string}).id).catch(e=>{
      chat.current=undefined;throw e;
    });
    open(item);
  }
  async function save(item:Preview){
    download(await request(client,path+"/files/"+item.source+"/download"),item.filename);
  }
  async function bundle(source:string){
    const blob=await request(client,path+"/report/"+source+"/download");
    download(blob,board.title+"_보고서 포함 전체취합본.hwpx");
  }
  function link(t:Target){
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
  const attention=board.targets.filter(t=>!t.applied||t.status==="review");
  const group=filter==="attention"?attention:board.targets.filter(t=>filter==="all"||t.status===filter);
  const term=agency(query).toLowerCase();
  const rows=term?group.filter(t=>agency(t.name).toLowerCase().includes(term)):group;
  const linked=rows.filter(url);
  const all=filter==="all"&&!term;
  function choose(next:typeof filter){
    say("");select(next);
    if(next==="all")search("");
    controls.current?.scrollIntoView({block:"start"});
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
  const missing=board.targets.filter(t=>!url(t)).length;
  const alerts=<>
    {error&&<div role="alert">{error}</div>}
    {notice&&<div className="collection-notice" role="status">{notice}</div>}
    {!stale&&board.delayed>0&&<div role="alert">{board.delayed}곳의 작성 상태를 확인 중입니다. 제출 이력은 그대로 유지됩니다.</div>}
    {stale&&<div role="alert">갱신이 지연되어 마지막으로 확인한 현황을 표시합니다. 자동으로 다시 시도합니다.</div>}
  </>;
  return <div className="panel-body collection-board">
    <div className="collection-overview">
      <Back home={home} disabled={busy}/>
      <div><h3>{board.title}</h3><span>제출 기한 {board.deadline}</span></div>
      <div><b className="collection-total">{board.applied}/{board.total}</b> 기관 반영</div>
    </div>
    <progress value={board.applied} max={board.total} aria-label="반영 기관 수"/>
    {held.length>0&&<div className="collection-held" role="status">
      <b>보완 필요 · 이전본 반영 중 {held.length}곳</b>
      <span>{held.map(t=>t.name).join(", ")}</span>
      <button className="secondary" onClick={()=>{clear();if(held.length===1)show(held[0].id);else{search("");choose("review");}}}>
        {held.length===1?"보완 위치 보기":"보완 기관 보기"}</button>
    </div>}
    <MailBox initialCheck={checkOnStart} mailbox={mailbox} client={client} board={board} busy={busy} act={mailAction} preview={view}/>
    {outdated&&!isCurrentReport(board)&&<div role="status" className="collection-notice">반영 자료가 바뀌어 이전 보고서를 열지 않았습니다. 아래에서 갱신 상태를 확인하세요.</div>}
    <div className="collection-results">
      <CollectionReport initialSettings={settings} onSettingsClose={settingsClosed} board={board} busy={busy} act={mailAction} view={viewReport} save={save} bundle={bundle}/>
      <Aggregate board={board} busy={busy} act={mailAction} view={view} save={save}/>
    </div>
    <p className="collection-guide">링크를 가진 사람은 누구나 작성·제출할 수 있습니다. 각 기관에 해당 링크만 직접 보내세요. 메일 회신도 한 번만 집계합니다.</p>
    {missing>0&&<div role="alert">{missing}곳에 작성 링크가 없습니다. 해당 기관에서 생성 재시도 또는 링크 재발급을 선택하세요.</div>}
    {!current&&alerts}
    <div ref={controls} aria-hidden="true"/>
    <div className="collection-controls">
      <div className="collection-filter" role="group" aria-label="제출 상태 필터">
        <button aria-pressed={filter==="all"} onClick={()=>choose("all")}>전체 {board.total}</button>
        <button className="collection-attention" aria-pressed={filter==="attention"} onClick={()=>choose("attention")}>미반영·보완 {attention.length}곳</button>
        {(Object.keys(statuses) as Target["status"][]).map(status=><button key={status} aria-pressed={filter===status}
          onClick={()=>choose(status)}>{statuses[status]} {board.targets.filter(t=>t.status===status).length}</button>)}
      </div>
      <div className="collection-search">
        <input type="search" aria-label="기관명 검색" placeholder="기관명 검색" value={query}
          onChange={e=>{say("");search(e.target.value);}}/>
        <span role="status">{rows.length}곳</span>
        <button className="secondary" disabled={busy||!rows.length} onClick={()=>void copy("names")}>기관명 복사</button>
        <button className="primary" disabled={busy||!linked.length} onClick={()=>void copy("links")}><Icon name="copy" size={15}/>
          {all&&!missing?"전체 링크 복사":linked.length+"곳 링크 복사"}</button>
      </div>
      <div className="collection-heading" aria-hidden="true"><span>기관명</span><span>상태</span><span>최근 제출 · 한국시간</span><span>자료 및 링크</span></div>
    </div>
    {!rows.length&&<p className="collection-no-rows">{term?"조건에 맞는 기관이 없습니다.":"이 상태의 기관이 없습니다."}
      <button className="collection-more" onClick={()=>choose("all")}>전체 기관 보기</button></p>}
    {rows.map(t=>{
      const used=applied(t),latest=pending(t)??used;
      const candidates=board.candidates?.filter(c=>c.target===t.id).length;
      return <div className="collection-row" key={t.id}>
      <strong>{t.name}{latest&&<small>{channels(latest)}</small>}
        {!!candidates&&<small>확인할 후보 {candidates}건</small>}</strong>
      <span className="collection-state" data-status={t.status}>
        {statuses[t.status]}{t.status==="review"?(used&&" · 이전본 반영 중"):(t.revising&&" · 수정 중")}
      </span>
      <span className="collection-when">{latest?when(latest):"—"}</span>
      <div>{primary(t)}<button className="collection-more" disabled={busy} onClick={()=>{clear();show(t.id);}}>상세<Icon name="right" size={14}/></button></div>
    </div>;})}
    {current&&<Modal title={current.name} variant="collection collection-detail" closeLabel="상세 닫기" close={()=>{if(!busy){show("");clear();}}}>
      <div className="panel-body">
        {review&&<Review target={current} item={review} link={url(current)} busy={busy} act={mailAction} view={view}
          accepted={()=>say(current.name+"의 보완본을 정상 처리해 반영했습니다.")}/>}
        <h3>공동 작성본</h3>
        <p>작성 중인 변경은 제출한 뒤에만 현황에 반영됩니다.</p>
        <div className="collection-detail-actions">
          {current.doc&&<button className="secondary" disabled={busy} onClick={()=>void draft(current)}>작성본 보기</button>}
          {link(current)}
          {url(current)&&<button className="collection-more" disabled={busy} onClick={()=>void change(current,"reissue")}>링크 재발급</button>}
        </div>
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
            {s.channels.includes("mail")&&current.draft&&s.state!=="candidate"&&s.state!=="ignored"&&
              <button className="secondary" disabled={busy} onClick={()=>{clear();prepare({target:current,submission:s});}}>작성본으로 보완</button>}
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
    {preview&&chat.current&&<Reader key={preview.source} label={label} item={preview} client={client} chat={chat.current} save={save} close={()=>open(undefined)}>
      {viewed&&<ReportComparison board={board} view={view}/>}
      {preview.report&&(!viewed||!latest)&&
        <div className="collection-old-report" role="status">
          <span>{historical?"이전 확정본":"이전 판본 또는 검토 중인 초안"}을 보고 있습니다.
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

function Reader({client,chat,item,save,close,children,label}:Pick<Props,"client"|"close">&{
  children:React.ReactNode;label?:string;chat:Promise<string>;item:Preview;save:(item:Preview)=>Promise<void>;
}){
  const {source,filename:name,title,time,issues,compilation}=item;
  const kind=item.report?"한 쪽 보고서":compilation?"전체취합본":"제출본";
  const scope=item.report||compilation;
  const frame=useRef<HTMLIFrameElement>(null);
  const [ready,show]=useState(false);
  const [error,fail]=useState("");
  const [issue,report]=useState("");
  useEffect(()=>{
    let active=true,editor:Editor|undefined;
    async function load(){
      const key=await chat;
      if(!active)return;
      const e=await Editor.start(client,key,()=>{
        if(active&&editor?.invalid&&!editor.connected)fail(editor.invalid);
      });
      editor=e;
      if(!active){e.close();return;}
      await e.connect(frame.current!);
      await e.prepare({id:source,name,readonly:true,openDirect:true});
      if(e.source!==source||!e.state?.readonly)throw Error("선택한 판본을 확인할 수 없습니다.");
      if(active)show(true);
    }
    void load().catch(e=>{if(active){fail(explain(e));editor?.close();}});
    return ()=>{active=false;editor?.close();};
  },[chat,client,source,name]);
  async function download(){
    report("");
    try{await save(item);}
    catch(e){report(message(e));}
  }
  return <Modal title={label?title+" · "+label:title} variant="collection-reader" close={close} closeLabel={item.report?"보고서 닫기":kind+" 닫기"}>
    <div className="collection-tools">
      <span>읽기 전용{scope?" · "+scope:time?" · "+hhmm.format(time*1000)+" 제출":""}</span>
      <button className="secondary" onClick={()=>void download()}><Icon name="download" size={16}/>HWPX 다운로드</button>
    </div>
    {children}
    {!!issues?.length&&<details className="collection-reader-issues" open>
      <summary>접수 당시 보완 위치 {issues.length}건</summary><Issues items={issues}/>
    </details>}
    {issue&&<div role="alert">{issue}</div>}
    {error?<div role="alert">{error} 원본 HWPX를 내려받아 확인할 수 있습니다.</div>:
      !ready&&<div role="status">온편집에서 문서를 여는 중…</div>}
    <iframe ref={frame} title={"온편집 "+kind} data-ready={ready&&!error} referrerPolicy="no-referrer"
      sandbox="allow-scripts allow-same-origin" allow="clipboard-read 'none'; clipboard-write 'none'"/>
  </Modal>;
}
