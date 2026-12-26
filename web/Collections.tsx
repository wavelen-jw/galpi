import {useEffect,useRef,useState} from "react";
import {Icon,Modal} from "./ui";
import {request,type PanelTarget,type TeamClient} from "./Teams";
import {Editor,explain} from "./onedit";
import type {Doc} from "./chatTypes";
import {useLibraryPages} from "./libraryPages";
import {workspaceTitle,type Space} from "./workspace";
import {DiffSummary,type Difference} from "./Versions";
import {MailBox,MailDraft,MailPicker,Recipients,agency,applied,attachmentName,channels,edition,failure as message,mappings,staleSelection,submitted,
  type Candidate,type MailInfo,type Preview,type Sent} from "./CollectionMail";
import {MailStart,WorksAccount,useMailbox,type Mailbox,type Provider} from "./WorksMail";
import {Issues,type Issue} from "./CollectionIssues";
import {Aggregate,Review,type Compilation} from "./CollectionReview";
import {CollectionReport,type Report} from "./CollectionReport";
import "./collections.css";

type Summary={id:string;title:string;deadline:string;total:number;applied:number};
export type Submission={id:string;source:string;number:number;time:number;mailTime:number|null;channels:string[];senders:string[];
  state:"applied"|"previous"|"candidate"|"ignored"|"review";difference:Difference|null;issues?:Issue[];overridden?:boolean};
const statuses={waiting:"미제출",editing:"작성 중",review:"보완 필요",submitted:"반영 완료"};
export type Target={applied:string|null;draft:string|null;stamp:string;opened:boolean;dirty:boolean;id:string;name:string;team:string|null;doc:string|null;token:string|null;
  status:keyof typeof statuses;revising:boolean;history:Submission[];review:string|null;request:string};
export type Board=Summary & {targets:Target[];delayed:number;mail:MailInfo|null;candidates:Candidate[];compilation:Compilation|null;report:Report|null};
type Props={client:TeamClient;close:()=>void;refresh:()=>void;spaces?:Space[];
  read:(path:string,method:string,body?:unknown)=>Promise<unknown>;download:(blob:Blob,name:string)=>void};

const hhmm=new Intl.DateTimeFormat("ko-KR",{timeZone:"Asia/Seoul",month:"numeric",day:"numeric",
  hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23"});
const when=(s:Submission)=>hhmm.format(s.time*1000);
const url=(t:Target)=>t.doc&&t.token?location.origin+"/#join="+t.doc+"."+t.token:"";
const pending=(t:Target)=>t.review?t.history.find(s=>s.id===t.review):undefined;

export function Collections(props:Props){
  const [jobs,list]=useState<Summary[]>();
  const mailbox=useMailbox(props.client);
  const [board,open]=useState<Board>();
  const [creating,create]=useState(false);
  const [error,fail]=useState("");
  const [loading,lock]=useState(false);
  const [retry,reload]=useState(0);
  const home=()=>{list(undefined);open(undefined);create(false);fail("");};
  useEffect(()=>{
    if(creating||board)return;
    let active=true;
    request(props.client,"/collections").then(items=>{if(active)list(items);})
      .catch(e=>{if(active)fail(message(e));});
    return ()=>{active=false;};
  },[props.client,creating,board,retry]);

  async function visit(id:string){
    lock(true);fail("");
    try{open(await request(props.client,"/collections/"+id));}
    catch(e){fail(message(e));}
    finally{lock(false);}
  }
  return <Modal title="자료 취합" variant={"collection"+(board?" is-board":"")} close={()=>{if(!loading)props.close();}}>
    {board?<Dashboard {...props} mailbox={mailbox} initial={board} home={home}/>:
      creating?<Create {...props} mailbox={mailbox} busy={loading} lock={lock} home={home} done={result=>{props.refresh();open(result);}}/>:
      <div className="panel-body collection-jobs">
        <div className="collection-tools">
          <h3>내 취합 업무</h3>
          <button className="primary" disabled={loading} onClick={()=>{fail("");create(true);}}><Icon name="plus" size={16}/>새 취합</button>
        </div>
        <WorksAccount mailbox={mailbox} busy={loading}/>
        {error?<div role="alert">{error} <button className="secondary" onClick={()=>{fail("");reload(n=>n+1);}}>다시 불러오기</button></div>:
          !jobs?<p role="status">취합 목록을 불러오는 중…</p>:
          !jobs.length?<div className="collection-empty"><Icon name="report" size={32}/>
            <b>한글 서식 한 개로 시작하세요</b><p>기관별 작성 링크를 만들고 제출 현황과 이전 제출본을 한곳에서 확인합니다.</p>
          </div>:null}
        {jobs?.map(job=><button className="collection-job" disabled={loading} key={job.id} onClick={()=>void visit(job.id)}>
          <span><strong>{job.title}</strong><small>제출 기한 {job.deadline}</small></span>
          <b>{job.applied}/{job.total} 반영</b><Icon name="right" size={17}/>
        </button>)}
      </div>}
  </Modal>;
}

function LibraryPicker({read,spaces,choose,close}:Pick<Props,"read"|"spaces"|"close"> & {choose:(f:Doc)=>void}){
  const [query,search]=useState("");
  const page=useLibraryPages(read,true,undefined,query.trim(),false,0,false,"latest","hancom");
  const files=page.docs.filter(f=>/\.hwpx$/i.test(f.name));
  return <Modal title="업무공간에서 원본 선택" variant="collection collection-picker" close={close}>
    <div className="panel-body">
      <input type="search" data-initial-focus aria-label="HWPX 검색" placeholder="파일명으로 검색" value={query}
        onChange={e=>search(e.target.value)}/>
      {files.map(f=><button key={f.id} className="collection-job" onClick={()=>choose(f)}>
        <Icon name="file"/><span><b>{f.name}</b><small>{workspaceTitle(spaces,f.workspace)} · v{f.version}</small></span>
      </button>)}
      {page.failed?<button className="secondary" onClick={page.reload}>다시 불러오기</button>:
        page.loading?<p role="status">문서를 찾고 있습니다.</p>:
        page.more?<button className="secondary" ref={page.marker} onClick={page.next}>다음 문서 보기</button>:
        !files.length?<p>선택할 수 있는 HWPX가 없습니다.</p>:null}
    </div>
  </Modal>;
}

function Back({home,disabled}:{home:()=>void;disabled?:boolean}){
  return <button className="collection-back" type="button" disabled={disabled} onClick={home}><Icon name="right" size={16}/>취합 목록</button>;
}

function Create({client,spaces,read,home,done,busy,lock,mailbox}:Props & {mailbox:Mailbox;
  home:()=>void;done:(result:Board)=>void;busy:boolean;lock:(pending:boolean)=>void;
}){
  const picker=useRef<HTMLInputElement>(null);
  const [selecting,select]=useState(false);
  const [source,pick]=useState<File|Doc>();
  const [mailPicker,browse]=useState<Provider>();
  const [mail,setMail]=useState<Sent>();
  const [attachment,attach]=useState("");
  const [title,rename]=useState("");
  const [deadline,due]=useState("");
  const [text,write]=useState("");
  const [error,fail]=useState("");
  const requestId=useRef("");
  const recipients=mappings(mail?.recipients??[]);
  const lines=[...recipients.map(r=>r.name),...text.split(/\r?\n/).map(agency).filter(Boolean)];
  const names=[...new Set(lines)];
  const stale=staleSelection(mailbox,mail);
  const ready=!stale&&(source||attachment)&&title.trim()&&deadline&&names.length>0;
  function loadMail(item:Sent){
    requestId.current="";browse(undefined);fail("");setMail(item);
    if(item.title||mail?.title===title)rename(item.title);
    if(item.deadline||mail?.deadline===deadline)due(item.deadline);
    const available=item.files.filter(f=>!f.expired);
    if(available.length===1){attach(available[0].id);pick(undefined);}
    else attach("");
  }
  const suggest=(name:string)=>name.replace(/\.hwpx$/i,"");
  function choose(file:File|Doc){
    select(false);fail("");requestId.current="";
    if(!/\.hwpx$/i.test(file.name)||(file instanceof File&&!file.size)){
      fail("내용이 있는 HWPX 파일을 선택하세요.");pick(undefined);return;
    }
    if(!title.trim()||source&&title===suggest(source.name))rename(suggest(file.name));
    attach("");pick(file);
  }
  async function submit(){
    if(!ready||busy)return;
    if(Array.from(title.trim()).length>200){fail("취합명을 200자 이내로 입력해 주세요.");return;}
    lock(true);fail("");
    const form=new FormData();
    form.set("requestId",requestId.current ||= crypto.randomUUID());
    form.set("title",title.trim());
    form.set("deadline",deadline);
    form.set("names",JSON.stringify(names));
    if(mail)form.set("mail",JSON.stringify({id:mail.id,recipients}));
    if(attachment)form.set("attachment",attachment);
    else if(source instanceof File)form.set("file",source);
    else if(source)form.set("source",source.id);
    try{done(await request(client,"/collections","POST",form));}
    catch(e){
      const file=mail?.files.find(f=>f.id===attachment);
      fail(file?.expires?message(e)+" 기한부 첨부의 만료 여부를 확인하거나 원본 HWPX를 직접 선택하세요.":message(e));
    }
    finally{lock(false);}
  }
  return <div className="panel-body">
    <div className="collection-tools">
      <Back home={home} disabled={busy}/>
      <MailStart mailbox={mailbox} busy={busy} label={mail?"요청 메일 변경":"요청 메일 선택"} pick={browse}/>
    </div>
    <form className="collection-create" onSubmit={e=>{e.preventDefault();void submit();}} onChange={()=>{requestId.current="";}}>
      <fieldset disabled={busy}>
        {mail&&<div className="collection-request">
          <strong>{mail.title}</strong>
          <button className="collection-more" type="button" onClick={()=>{setMail(undefined);attach("");requestId.current="";}}>선택 해제</button>
          {stale?<small role="alert">{stale}</small>:mail.files.length?<select aria-label="메일 첨부 서식" value={attachment} onChange={e=>{
            attach(e.target.value);if(e.target.value)pick(undefined);
          }}>
            <option value="">메일 첨부 서식 선택</option>
            {mail.files.map(f=><option key={f.id} disabled={f.expired} value={f.id}>{attachmentName(f)}</option>)}
          </select>:<small>첨부된 HWPX가 없습니다. 원본을 직접 선택하세요.</small>}
          {mail.files.some(f=>f.expired)&&<small>만료된 기한부 첨부는 사용할 수 없습니다. 다른 첨부나 원본 HWPX를 선택하세요.</small>}
        </div>}
        <strong>원본 HWPX</strong>
        <input ref={picker} hidden type="file" aria-label="원본 HWPX 선택" accept=".hwpx" onChange={e=>{
          const file=e.target.files?.[0];e.target.value="";if(file)choose(file);
        }}/>
        <div className="collection-source">
          {attachment&&<b><Icon name="file"/>{mail?.files.find(f=>f.id===attachment)?.name} · 메일 첨부</b>}
          {source&&<b><Icon name="file"/>{source.name}{!(source instanceof File)&&" · v"+source.version}</b>}
          <button type="button" className="secondary" onClick={()=>picker.current?.click()}><Icon name="clip" size={16}/>기기에서 선택</button>
          <button type="button" className="secondary" onClick={()=>select(true)}><Icon name="folder" size={16}/>업무공간에서 선택</button>
        </div>
        <div className="collection-fields">
          <label>취합명<input required aria-label="취합명" value={title} onChange={e=>rename(e.target.value)} placeholder="파일명으로 제안합니다"/></label>
          <label>제출 기한<input type="date" required aria-label="제출 기한" value={deadline} onChange={e=>due(e.target.value)}/></label>
        </div>
        {mail&&<Recipients items={mail.recipients} change={recipients=>setMail({...mail,recipients})}/>}
        <label>{mail?"추가 기관":"대상 기관"} <span aria-live="polite">{names.length}곳{lines.length>names.length&&" · 중복 "+(lines.length-names.length)+"개 제외"}</span>
          <textarea required={!recipients.length} aria-label="대상 기관" value={text} onChange={e=>write(e.target.value)} rows={mail?2:5} placeholder="기관명을 한 줄에 하나씩 붙여 넣으세요."/>
        </label>
        <small>빈 줄과 중복된 기관명은 제외합니다. 원본은 보존하고 기관마다 작성본과 전용 링크를 만듭니다.</small>
        {error&&<div role="alert">{error}</div>}
        <button className="primary" disabled={!ready}>{busy?names.length+"곳의 작성본과 링크를 만드는 중…":"취합 시작"}</button>
      </fieldset>
    </form>
    {mailPicker&&<MailPicker key={mailPicker==="works"?mailbox.works?.generation:mailPicker} client={client} provider={mailPicker} mailbox={mailbox} choose={loadMail} close={()=>browse(undefined)}/>}
    {selecting&&<LibraryPicker read={read} spaces={spaces} choose={choose} close={()=>select(false)}/>}
  </div>;
}

function Dashboard({client,home,initial,refresh,close,download,read,mailbox}:Props & {initial:Board;home:()=>void;mailbox:Mailbox}){
  const [board,update]=useState(initial);
  const [filter,select]=useState<"all"|Target["status"]>("all");
  const [detail,show]=useState("");
  const [preview,open]=useState<Preview>();
  const [repair,prepare]=useState<{target:Target;submission:Submission}>();
  const [error,fail]=useState("");
  const [stale,warn]=useState(false);
  const [busy,lock]=useState(false);
  const [notice,say]=useState("");
  const [manual,copyByHand]=useState("");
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
        if(active){update(result);warn(false);}
      }catch{if(active)warn(true);}
      finally{loading=false;}
    }
    const timer=window.setInterval(poll,3000);
    document.addEventListener("visibilitychange",poll);
    return ()=>{active=false;clearInterval(timer);document.removeEventListener("visibilitychange",poll);};
  },[client,path,busy]);

  function clear(){fail("");say("");}
  async function copy(target?:Target){
    clear();
    const text=target?url(target):board.targets.filter(url).map(t=>t.name+"\t"+url(t)).join("\n");
    try{
      await navigator.clipboard.writeText(text);
      say(target?target.name+" 링크를 복사했습니다.":"기관명과 링크 "+(board.total-missing)+"개를 복사했습니다.");
    }catch{copyByHand(text);}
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
    lock(true);clear();
    try{
      const group=await request(client,"/"+t.team+"?focus="+t.doc);
      const doc=group.docs.find((d:PanelTarget["doc"])=>d.id===t.doc);
      if(!doc||!group.panel||!group.live||group.role!=="owner")throw Error("공동편집 연결과 관리 권한을 확인하세요.");
      await client.openPanel({...group.panel,doc,team:t.team,owner:true,allowPrint:true});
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
  const rows=board.targets.filter(t=>filter==="all"||t.status===filter);
  const missing=board.targets.filter(t=>!url(t)).length;
  const alerts=<>
    {error&&<div role="alert">{error}</div>}
    {notice&&<div className="collection-notice" role="status">{notice}</div>}
    {!stale&&board.delayed>0&&<div role="alert">{board.delayed}곳의 작성 상태를 확인 중입니다. 제출 이력은 그대로 유지됩니다.</div>}
    {stale&&<div role="alert">갱신이 지연되어 마지막으로 확인한 현황을 표시합니다. 자동으로 다시 시도합니다.</div>}
  </>;
  return <div className="panel-body collection-board">
    <div className="collection-tools">
      <Back home={home} disabled={busy}/>
      <button className="primary" disabled={busy||missing===board.total} onClick={()=>void copy()}><Icon name="copy" size={16}/>{missing?"발급된 링크 복사":"전체 링크 복사"}</button>
    </div>
    <div className="collection-overview">
      <div><h3>{board.title}</h3><span>제출 기한 {board.deadline}</span></div>
      <div><b className="collection-total">{board.applied}/{board.total}</b> 기관 반영</div>
    </div>
    <progress value={board.applied} max={board.total} aria-label="반영 기관 수"/>
    <div className="collection-filter" role="group" aria-label="제출 상태 필터">
      <button aria-pressed={filter==="all"} onClick={()=>{say("");select("all");}}>전체 {board.total}</button>
      {(Object.keys(statuses) as Target["status"][]).map(status=><button key={status} aria-pressed={filter===status}
        onClick={()=>{say("");select(status);}}>{statuses[status]} {board.targets.filter(t=>t.status===status).length}</button>)}
    </div>
    <MailBox mailbox={mailbox} client={client} board={board} busy={busy} act={mailAction} preview={view}/>
    <div className="collection-results">
      <CollectionReport board={board} busy={busy} act={mailAction} view={view} save={save} bundle={bundle}/>
      <Aggregate board={board} busy={busy} act={mailAction} view={view} save={save}/>
    </div>
    <p className="collection-guide">링크를 받은 사람은 누구나 해당 기관의 문서를 편집하고 제출할 수 있습니다. 기관별로 해당 링크만 전달하세요.</p>
    {missing>0&&<div role="alert">{missing}곳에 작성 링크가 없습니다. 해당 기관에서 생성 재시도 또는 링크 재발급을 선택하세요.</div>}
    {!current&&alerts}
    <div className="collection-heading" aria-hidden="true"><span>기관명</span><span>상태</span><span>최근 제출 · 한국시간</span><span>자료 및 링크</span></div>
    {!rows.length&&<p className="collection-no-rows">이 상태의 기관이 없습니다.</p>}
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
          const title=active?"현재 반영본":s.id===current.review?"보완 필요":s.state==="candidate"?"확인할 후보":
            s.state==="ignored"?"제외한 후보":s.issues?.length&&!s.overridden?"이전 보완본":"이전 제출본";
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
    {preview&&chat.current&&<Reader item={preview} client={client} chat={chat.current} save={save} close={()=>open(undefined)}/>}
    {manual&&<Modal title="링크 직접 복사" variant="collection" close={()=>copyByHand("")}>
      <div className="panel-body">
        <p>브라우저가 복사를 허용하지 않았습니다. 선택된 내용을 직접 복사하세요.</p>
        <textarea aria-label="작성 링크" data-initial-focus readOnly rows={5} value={manual} onFocus={e=>e.target.select()}/>
      </div>
    </Modal>}
  </div>;
}

function Reader({client,chat,item,save,close}:Pick<Props,"client"|"close">&{
  chat:Promise<string>;item:Preview;save:(item:Preview)=>Promise<void>;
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
  return <Modal title={title} variant="collection-reader" close={close} closeLabel={item.report?"보고서 닫기":kind+" 닫기"}>
    <div className="collection-tools">
      <span>읽기 전용{scope?" · "+scope:time?" · "+hhmm.format(time*1000)+" 제출":""}</span>
      <button className="secondary" onClick={()=>void download()}><Icon name="download" size={16}/>HWPX 다운로드</button>
    </div>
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
