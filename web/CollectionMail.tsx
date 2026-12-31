import {useEffect,useState} from "react";
import {request,type TeamClient} from "./Teams";
import {Icon,Modal} from "./ui";
import {DiffSummary,type Difference} from "./Versions";
import type {Board,Target,Submission} from "./Collections";
import {MailStart,WorksButton,type Mailbox,type Provider} from "./WorksMail";
import {Issues,type Issue} from "./CollectionIssues";

type Letter={id:string;title:string;time:number};
export type Recipient={name:string;email:string};
type Attachment={id:string;name:string;expires?:number;expired?:boolean};
export type Sent=Letter & {generation?:string;deadline:string;recipients:Recipient[];files:Attachment[]};
export type MailInfo={dispatched?:boolean;provider:Provider;title:string;last:number|null;pending:number;unchecked:string[];error:string;checking:boolean;ignored:number};
export type Candidate={id:string;source:string;time:number;sender:string;subject:string;filename:string;reason:string;
  target:string|null;difference:Difference|null;issues?:Issue[]};
export type Preview={job?:string;source:string;title:string;filename:string;time?:number;issues?:Issue[];compilation?:string;report?:string;
  receipt?:{target:string;id:string}};
type Action=(suffix:string,body?:object)=>Promise<Board>;
type MailActions={board:Board;busy:boolean;act:Action;preview:(item:Preview)=>void};
export const failure=(e:unknown)=>e instanceof Error&&!(e instanceof TypeError)?e.message:"네트워크 연결을 확인하고 다시 시도하세요.";
const clock=new Intl.DateTimeFormat("ko-KR",{timeZone:"Asia/Seoul",year:"numeric",month:"numeric",day:"numeric",
  hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23"});
export const stamp=(time:number)=>time?clock.format(time*1000):"시각 미상";
export const attachmentName=(f:Attachment)=>f.name+(f.expires===undefined?"":f.expired?" · 기한부 첨부 만료":" · 기한부 첨부 ("+stamp(f.expires)+"까지)");
export function staleSelection(mailbox:Mailbox,mail?:Sent){
  return mail?.generation!==undefined&&mail.generation!==mailbox.works?.generation?
    "네이버웍스 연결이 바뀌었습니다. 요청 메일을 다시 선택하세요.":"";
}
export const applied=(t:Target)=>t.history.find(s=>s.id===t.applied);
export const edition=(s:Submission)=>s.number?"v"+s.number:s.channels.includes("weekly")?"주간계획":s.channels.includes("form")?"서식 작성본":"메일";
export const channels=(s:Submission)=>s.channels.map(c=>c==="mail"?"메일":c==="weekly"?"주간계획 제출":c==="form"?"서식 채우기":"공동편집").join(" · ");
export const submissionLabel=(t:Target,s:Submission)=>s.id===t.applied?"현재 반영본":s.id===t.review?"보완 필요":
  s.state==="candidate"?"확인할 후보":s.state==="ignored"?"제외한 후보":s.issues?.length&&!s.overridden?"이전 보완본":"이전 제출본";
export function submitted(t:Target,s:Submission):Preview{
  const version=edition(s);
  // Mail has no shared version. Different weekly files can each start at v1.
  // Include the receipt even for two submissions from the same second.
  const time=new Date((s.time+9*3600)*1000).toISOString().slice(0,19).replace(/:|-/g,"").replace("T","-");
  const fileVersion=s.number&&!s.channels.includes("weekly")?version:version+"_"+time+"_"+s.id.slice(-8);
  return {title:t.name+" · 제출본 "+version,receipt:{target:t.id,id:s.id},
    filename:t.name+"_제출본_"+fileVersion+".hwpx",source:s.source,time:s.time,issues:s.issues};
}
export const agency=(s:string)=>s.normalize("NFC").trim().replace(/\s+/g," ");
export function mappings(recipients:Recipient[]){
  return recipients.map(r=>({...r,name:agency(r.name)})).filter(r=>r.name);
}

export function MailPicker({client,provider,mailbox,choose,close}:{client:TeamClient;provider:Provider;mailbox:Mailbox;choose:(detail:Sent)=>void;close:()=>void}){
  const [list,display]=useState<Letter[]>();
  const [busy,lock]=useState(false);
  const [query,search]=useState("");
  const [error,fail]=useState("");
  const [retry,reload]=useState(0);
  const term=provider==="works"?query.trim():"";
  useEffect(()=>{
    let active=true;
    // IMAP already has the full list. Query the remote search endpoint only for a non-empty term.
    const timer=window.setTimeout(()=>{
      const params="?provider="+provider+(term?"&q="+encodeURIComponent(term):"");
      request(client,"/collections/mail/sent"+params).then(items=>{if(active)display(items);})
        .catch(()=>{if(active)fail("보낸 메일을 불러오지 못했습니다. 메일함 연결을 확인해 주세요.");});
    },term?350:0);
    return ()=>{active=false;clearTimeout(timer);};
  },[client,provider,term,retry]);
  async function select(id:string){
    lock(true);fail("");
    try{
      const detail=await request(client,"/collections/mail/sent/"+encodeURIComponent(id));
      choose({...detail,generation:provider==="works"?mailbox.works?.generation:undefined});
    }
    catch{fail("선택한 메일을 확인할 수 없습니다. 보낸 메일을 다시 선택하세요.");}
    finally{lock(false);}
  }
  const results=provider==="works"?list:list?.filter(item=>item.title.toLowerCase().includes(query.trim().toLowerCase()));
  return <Modal title="보낸 요청 메일 선택" variant="collection collection-picker collection-mail-picker" close={()=>{if(!busy)close();}}>
    <div className="panel-body">
      <input type="search" data-initial-focus aria-label="보낸 메일 검색" disabled={busy}
        placeholder={provider==="works"?"네이버웍스 보낸 메일 검색":"제목으로 검색"} value={query}
        onChange={e=>{
          if(provider==="works"&&term!==e.target.value.trim()){display(undefined);fail("");}
          search(e.target.value);
        }}/>
      {error&&<div role="alert">{error}
        <div className="collection-mail-actions">
          <button className="secondary" onClick={()=>{fail("");display(undefined);reload(n=>n+1);}}>다시 불러오기</button>
          {provider==="works"&&<WorksButton mailbox={mailbox} busy={busy}/>}
        </div>
        {mailbox.error}
      </div>}
      {!error&&(!list||busy)&&<p role="status">메일을 확인하고 있습니다.</p>}
      {results?.length===0&&<p>선택할 수 있는 요청 메일이 없습니다.</p>}
      {results?.map(item=><button className="collection-job collection-sent" key={item.id} disabled={busy} onClick={()=>void select(item.id)}>
        <Icon name="mail"/><span><b>{item.title||"제목 없음"}</b><small>{stamp(item.time)}</small></span>
        <Icon name="right" size={17}/>
      </button>)}
    </div>
  </Modal>;
}

export function Recipients({items,targets,duplicates,change}:{
  items:Recipient[];targets?:Target[];duplicates?:Set<string>;change:(rows:Recipient[])=>void;
}){
  // Keep both rows in view while a name is being corrected, including during Korean composition.
  const [subset,show]=useState<Set<string>>();
  const repeated=items.filter(r=>duplicates?.has(agency(r.name)));
  function edit(index:number,name:string){change(items.map((r,i)=>i===index?{...r,name}:r));}
  if(!items.length)return <p>받는 사람 정보를 찾지 못했습니다. 기관이 불분명한 회신은 후보에서 확인하세요.</p>;
  return <div className="collection-recipients">
    <strong>받는 사람별 기관명</strong>
    {(subset||repeated.length>0)&&<button type="button" className="collection-more"
      onClick={()=>show(subset?undefined:new Set(repeated.map(r=>r.email)))}>
      {subset?"수신자 전체 보기":"중복 수신자만 보기"}
    </button>}
    <small>같은 기관명은 한 곳으로 합칩니다. 기관을 모르면 비워 두고 회신 후보에서 확인하세요.</small>
    <div>{items.map((r,i)=>(!subset||subset.has(r.email))&&<label key={i}>
      <span>{r.email}{duplicates?.has(agency(r.name))&&<em>중복</em>}</span>
      {targets?<select aria-label={r.email+" 기관명"} value={r.name} onChange={e=>edit(i,e.target.value)}>
        <option value="">미지정</option>
        {targets.map(t=><option key={t.id} value={t.name}>{t.name}</option>)}
      </select>:<input aria-label={r.email+" 기관명"} value={r.name} placeholder="기관명" onChange={e=>edit(i,e.target.value)}/>}
    </label>)}</div>
  </div>;
}

function Connect({sent,board,busy,act,close,mailbox}:Pick<MailActions,"board"|"busy"|"act">&{sent:Sent;close:()=>void;mailbox:Mailbox}){
  const stale=staleSelection(mailbox,sent);
  const [recipients,change]=useState(()=>sent.recipients.map(r=>({
    email:r.email,name:board.targets.find(t=>t.name===agency(r.name))?.name??""
  })));
  const [error,fail]=useState("");
  async function link(){
    fail("");
    try{await act("/mail",{id:sent.id,recipients:mappings(recipients)});close();}
    catch(e){fail(failure(e));}
  }
  return <Modal title="요청 메일 연결" variant="collection collection-mail-connect" close={()=>{if(!busy)close();}}>
    <div className="panel-body">
      <h3>{sent.title}</h3>
      <p>{stamp(sent.time)} 발송 · 현재 취합의 서식, 기관 명단과 링크는 그대로 유지됩니다.</p>
      <fieldset disabled={busy||!!stale}>
        <Recipients items={recipients} targets={board.targets} change={change}/>
        {(stale||error)&&<div role="alert">{stale||error}</div>}
        <button className="primary" onClick={()=>void link()}>메일 연결</button>
      </fieldset>
    </div>
  </Modal>;
}

export function MailBox({client,mailbox,board,busy,act,preview,initialCheck}:MailActions & {initialCheck:boolean;client:TeamClient;mailbox:Mailbox}){
  const [picker,pick]=useState<Provider>();
  const [selected,select]=useState<Sent>();
  const [review,show]=useState(false);
  const [checking,check]=useState(false);
  const [error,fail]=useState("");
  async function scan(){
    fail("");check(true);
    try{await act("/check");}
    catch{fail("메일 확인 결과를 불러오지 못했습니다. 연결 상태를 확인한 뒤 다시 시도하세요.");}
    finally{check(false);}
  }
  const mail=board.mail;
  if(!mail&&!mailbox.enabled)return null;
  const working=initialCheck||checking||!!mail?.checking;
  const works=mail?.provider==="works"?mailbox.works:undefined;
  const disconnected=works&&(!works.connected||works.reauth);
  const problem=error||(works&&mailbox.error)||(disconnected?
    (works.available?"요청 메일을 보낸 네이버웍스 계정을 다시 연결하세요.":"네이버웍스 연결을 사용할 수 없습니다."):mail?.error);
  return <section className={mail?"collection-mail":"collection-mail optional-mail"} aria-label="메일 회신">
    {!mail?<div className="collection-tools">
      <span>이미 요청을 보냈다면 회신도 모을 수 있습니다.</span>
      <MailStart mailbox={mailbox} busy={busy} label="요청 메일 연결" pick={pick}/>
    </div>:<>
      <div className="collection-tools">
        <div className="collection-sync">
          <Icon name="mail" size={16}/>
          <span>{mail.provider==="works"?"네이버웍스":"메일"} · {mail.dispatched&&"발송한 요청의 회신 자동 확인 · "}{working?"회신 확인 중…":mail.last?"마지막 확인 "+stamp(mail.last):mail.dispatched?"첫 확인 대기":"‘메일 확인’을 눌러 기존 회신을 불러오세요."}
            {mail.ignored>0&&" · 제외 "+mail.ignored+"건"}
            {mail.title&&mail.title!==board.title&&<small>{mail.title}</small>}
          </span>
        </div>
        <div className="collection-mail-actions">
          {board.candidates.length>0&&<button className="secondary" aria-label="후보 확인" onClick={()=>show(true)}>
            후보 확인 <b>{board.candidates.length}</b></button>}
          {works?.available&&(disconnected||mail.error.includes("다시 연결"))&&<WorksButton mailbox={mailbox} busy={busy||working}/>}
          <button className="secondary" aria-label="메일 확인" disabled={busy||working||disconnected||!!works&&mailbox.busy} onClick={()=>void scan()}>
            <Icon name="refresh" size={15}/>{working?"확인 중…":"메일 확인"}
          </button>
        </div>
      </div>
      {(problem||mail.pending>0)&&<div role="alert">
        {problem} {mail.pending>0?"미확인 "+mail.pending+"건":mail.last?"마지막 확인 이후 미확인":"회신 미확인"}
        {!!mail.unchecked?.length&&<details>
          <summary>미확인 회신 보기</summary>
          <ul>{mail.unchecked.map((title,i)=><li key={i}>{title}</li>)}</ul>
        </details>}
      </div>}
    </>}
    {picker&&<MailPicker key={picker==="works"?mailbox.works?.generation:picker} client={client} provider={picker} mailbox={mailbox} choose={item=>{select(item);pick(undefined);}} close={()=>pick(undefined)}/>}
    {selected&&<Connect mailbox={mailbox} sent={selected} board={board} busy={busy} act={act} close={()=>select(undefined)}/>}
    {review&&<Modal title="회신 후보 확인" variant="collection collection-mail-review" closeLabel="후보 닫기" close={()=>{if(!busy)show(false);}}>
      <div className="panel-body">
        {board.candidates.length===0?<p role="status">확인할 후보가 없습니다.</p>:
          board.candidates.map(item=><CandidateRow key={item.id} item={item} board={board} busy={busy} act={act} preview={preview}/>)}
      </div>
    </Modal>}
  </section>;
}

function CandidateRow({item,board,busy,act,preview}:MailActions & {item:Candidate}){
  // Polling may change the applied submission while its comparison is open.
  const [{target,previous},select]=useState(()=>({
    target:item.target??"",previous:board.targets.find(t=>t.id===item.target)?.applied??null
  }));
  const [error,fail]=useState("");
  const selected=board.targets.find(t=>t.id===target);
  const changed=selected&&selected.applied!==previous;
  const prior=selected&&applied(selected);
  async function decide(action:"apply"|"ignore"){
    fail("");
    try{await act("/decide",{id:item.id,target,previous,action});}
    catch(e){fail(failure(e));}
  }
  return <article className="collection-candidate">
    <h3>{item.subject}</h3>
    <small>{item.sender} · {stamp(item.time)} · {item.filename}</small>
    <p>{item.reason}</p>
    {!!item.issues?.length&&<>
      <Issues items={item.issues}/>
      <small>이 버전을 반영하면 보완 항목도 정상 처리됩니다.</small>
    </>}
    <label>반영할 기관
      <select aria-label="기관 선택" disabled={busy} value={target} onChange={e=>{
        const target=e.target.value;
        select({target,previous:board.targets.find(t=>t.id===target)?.applied??null});fail("");
      }}>
        <option value="">기관 선택</option>
        {board.targets.map(t=><option key={t.id} value={t.id}>{t.name}</option>)}
      </select>
    </label>
    <div className="collection-mail-actions">
      {prior&&selected&&<button className="secondary" onClick={()=>preview(submitted(selected,prior))}>반영본 열기</button>}
      <button className="secondary" onClick={()=>preview({source:item.source,title:"회신 후보 · "+item.subject,
        filename:item.filename||"회신_후보.hwpx",time:item.time,issues:item.issues})}>후보 열기</button>
    </div>
    {prior&&selected?.id===item.target&&item.difference&&<div className="version-diff">
      <b>현재 반영본과 후보의 본문 차이</b><DiffSummary result={item.difference}/>
    </div>}
    {prior&&<small>반영하면 현재 버전은 이전 제출본으로 남습니다. 제외하면 현재 반영본을 유지합니다.</small>}
    {changed&&<div role="alert">검토 중 반영본이 바뀌었습니다. 새 반영본과 다시 비교해 주세요.
      <button className="secondary" onClick={()=>{select({target,previous:selected.applied});fail("");}}>새 반영본 기준으로 검토</button>
    </div>}
    {error&&<div role="alert">{error}</div>}
    <div className="collection-mail-actions">
      <button className="secondary" disabled={busy} onClick={()=>void decide("ignore")}>제외</button>
      <button className="primary" disabled={busy||!selected||changed} onClick={()=>void decide("apply")}>이 버전 반영</button>
    </div>
  </article>;
}

export function MailDraft({target,submission,busy,act,preview,live,close}:Pick<MailActions,"busy"|"act"|"preview"> & {
  target:Target;submission:Submission;live:()=>void;close:()=>void;
}){
  const weekly=submission.channels.includes("weekly");
  const original=weekly?"주간계획 원문":"메일 원문";
  const [error,fail]=useState("");
  async function apply(){
    fail("");
    try{
      await act("/"+target.id+"/draft",{id:submission.id,base:target.draft,previous:target.applied,stamp:target.stamp});
      close();
    }catch{fail("작성본이나 반영본이 변경되었거나 공동편집을 저장하지 못했습니다. 동기화한 뒤 이 창을 닫고 다시 시도하세요.");}
  }
  return <Modal title={weekly?"제출받은 주간계획 수정":"메일 제출본으로 보완"} variant="collection collection-mail-draft" close={()=>{if(!busy)close();}}>
    <div className="panel-body">
      <h3>{target.name} · {stamp(submission.mailTime??submission.time)}{weekly?" 제출":" 메일 발송"}</h3>
      {weekly&&<p><b>같은 작성 링크로 참여한 사람도 수정 내용을 볼 수 있습니다.</b> 혼자 검토할 내용은 취합한 주간계획에서 고치세요.</p>}
      <p>{original}을 같은 링크의 새 작성본으로 사용합니다. 기존 버전은 보존하고, 수정 제출하기 전까지 현재 반영본을 유지합니다.</p>
      <div className="collection-mail-actions">
        <button className="secondary" onClick={()=>preview({
          ...submitted(target,submission),title:target.name+" · "+original,time:submission.mailTime??submission.time
        })}>{original} 열기</button>
        {target.draft&&<button className="secondary" onClick={()=>preview({source:target.draft!,
          title:target.name+" · 작성본 마지막 저장본",filename:target.name+"_작성본.hwpx"})}>마지막 저장본 열기</button>}
        {target.opened&&<button className="secondary" onClick={live}>작성본 보기</button>}
      </div>
      {target.dirty&&<p>작성한 내용이 있습니다. 두 버전의 내용을 확인한 뒤 적용하세요.</p>}
      {target.opened&&<div role="alert">공동편집이 열려 있습니다. 모두 동기화한 뒤 적용하세요. 적용하면 현재 작업을 저장하고 공동편집을 종료합니다. 같은 링크로 다시 참여할 수 있습니다.</div>}
      {error&&<div role="alert">{error}</div>}
      <button className="primary" disabled={busy} onClick={()=>void apply()}>{busy?"적용 중…":"작성본에 적용"}</button>
    </div>
  </Modal>;
}
