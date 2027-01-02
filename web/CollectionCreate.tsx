import {Contacts} from "./CollectionContacts";
import exampleForm from "./collection-example.hwpx?url";
import {manifest} from "./FormAgent";
import {useEffect,useRef,useState} from "react";
import {Icon,Modal} from "./ui";
import {request} from "./Teams";
import {dayOff,koreanToday,nextBusinessDay} from "./collectionDates";
import type {Template,collectionDrafts} from "./collectionDraft";
import type {Doc} from "./chatTypes";
import {collectionRole,useLibraryPages} from "./libraryPages";
import {workspaceTitle} from "./workspace";
import type {Board,Props} from "./Collections";
import {MailPicker,Recipients,agency,attachmentName,failure,mappings,staleSelection,type Sent} from "./CollectionMail";
import {MailStart,type Mailbox,type Provider} from "./WorksMail";
import {bracketError,RosterPicker,type PriorForm,type Source} from "./CollectionRoster";
import {Directory} from "./CollectionDirectory";
import {firstThursday,WeeklyTime} from "./WeeklyReports";
import "./CollectionCreate.css";

// Route structured input to the same server preview as paste and HWPX.
const structured=(value:string)=>/[\t,;；，、()（）[\]【】]/.test(value)||
  /^\s*(?:수\s*신(?:\s*[처자]|\s*기\s*관)?|대상\s*기관|제출\s*기관)(?:\s*[:：]|\s|$)/m.test(value);

export function Back({home,disabled}:{home:()=>void;disabled?:boolean}){
  return <button className="collection-back" type="button" disabled={disabled} onClick={home}><Icon name="right" size={16}/>취합 목록</button>;
}

function ReuseNotice({read,file}:{read:Props["read"];file:Template}){
  const [doc,setDoc]=useState<Doc|null>();
  useEffect(()=>{
    let active=true;
    read("/account/library/lookup","POST",{ids:[file.id]}).then(rows=>{
      if(active)setDoc((rows as Doc[]).find(d=>d.id===file.id)??null);
    }).catch(()=>{if(active)setDoc(null);});
    return ()=>{active=false;};
  },[read,file.id]);
  if(doc===null)return <small role="alert">문서 용도를 확인하지 못했습니다. 배포할 서식의 내용을 확인하세요.</small>;
  return doc?.collectionRoles?.some(role=>role!=="template")?
    <small role="status">{collectionRole(doc)} v{doc.version}을 서식으로 선택했습니다. 기존 수치와 기관명도 함께 전달될 수 있으니 시작 전에 내용을 확인하세요.</small>:null;
}

function LibraryPicker({read,spaces,choose,close}:Pick<Props,"read"|"spaces"|"close"> & {choose:(f:Doc)=>void}){
  const [query,search]=useState("");
  const page=useLibraryPages(read,true,undefined,query.trim(),false,0,false,"latest","hancom");
  const files=page.docs.filter(f=>/\.hwpx$/i.test(f.name));
  return <Modal title="업무공간에서 원본 선택" variant="collection collection-picker" close={close}>
    <div className="panel-body">
      <input type="search" data-initial-focus aria-label="HWPX 검색" placeholder="파일명 또는 본문 검색" value={query}
        onChange={e=>search(e.target.value)}/>
      {files.map(f=><button key={f.id} className="collection-job" onClick={()=>choose(f)}>
        <Icon name="file"/><span><b>{f.name}</b><small>{workspaceTitle(spaces,f.workspace)} · v{f.version} · {collectionRole(f)||"일반 문서"}</small>{!f.approved&&<small>AI 자동 검색 제외 · 직접 서식 선택 가능</small>}
          {query.trim()&&page.hits?.[f.id]&&<small>{page.hits[f.id].kind==="name"?"파일명 일치":"본문 일치"}</small>}</span>
      </button>)}
      {page.failed?<button className="secondary" onClick={page.reload}>다시 불러오기</button>:
        page.loading?<p role="status">문서를 찾고 있습니다.</p>:
        page.more?<button className="secondary" ref={page.marker} onClick={page.next}>다음 문서 보기</button>:
        !files.length?<p>선택할 수 있는 HWPX가 없습니다.</p>:null}
    </div>
  </Modal>;
}

export function Create({formAgent,weeklyToday,client,spaces,read,home,done,busy,lock,mailbox,initialProvider,composer,draft,discard,reuse}:Props & {
  weeklyToday?:string;mailbox:Mailbox;initialProvider?:Provider;reuse?:boolean;discard:()=>void;draft:ReturnType<typeof collectionDrafts>;
  home:()=>void;done:(result:Board,openAi:boolean)=>void;busy:boolean;lock:(pending:boolean)=>void;
}){
  const picker=useRef<HTMLInputElement>(null);
  const [selecting,select]=useState(false);
  const plan=composer?.plan;
  const files=composer?.files??[];
  const [saved]=useState(()=>plan||reuse?undefined:draft.current);
  const defaultForm=plan?.rosterSource!=="document"&&files.length===1&&(!plan||plan.files.length===1)?"chat:"+files[0].id:"";
  const [roster,openRoster]=useState<Source|undefined>(reuse?"previous":plan?.rosterSource);
  const [prior,setPrior]=useState<PriorForm|undefined>(saved?.prior);
  const [summarize,collapse]=useState(false);
  const [directory,setDirectory]=useState(false);
  const [contacts,setContacts]=useState<Map<string,Set<string>>>(saved?.contacts??new Map());
  const [manual,pick]=useState<File|Template|undefined>(saved?.manual);
  const [choice,chooseSource]=useState(saved?.choice??(initialProvider&&!plan?"":defaultForm));
  const [provider,setProvider]=useState<Provider|null>();
  const [connecting,resume]=useState<string>();
  // Reopen the sent list only after the server confirms the grant initiated here.
  const connected=mailbox.works?.connected&&!mailbox.works.reauth;
  const mailPicker=connecting!==undefined&&connected&&!mailbox.busy&&!mailbox.error&&mailbox.works?.generation!==connecting?
    "works":provider===undefined&&!saved?initialProvider:provider;
  function browse(next:Provider|null){resume(undefined);setProvider(next);}
  const [mail,setMail]=useState<Sent|undefined>(saved?.mail);
  const [editedRecipients,revise]=useState<Sent["recipients"]|undefined>(saved?.editedRecipients);
  const [editedTitle,rename]=useState(saved?.editedTitle||plan?.title||undefined);
  const [editedDeadline,due]=useState(saved?.editedDeadline||plan?.deadline||undefined);
  const [openAi,configure]=useState(saved?.openAi??!!plan?.report);
  const [editedNames,write]=useState<string|undefined>(saved?.text);
  const [error,fail]=useState("");
  const requestId=useRef(saved?.requestId??"");
  // Resolve the exact selected edition against the active account. A missing
  // attachment must not silently fall back to another file or a newer edition.
  const selected=mail?.files.find(f=>"mail:"+f.id===choice&&!f.expired);
  const source=choice==="manual"?manual:files.find(f=>"chat:"+f.id===choice);
  const previous=choice==="previous"?prior:undefined;
  const options:{value:string;label:string;expired?:boolean}[]=[
    ...(prior?[{value:"previous",label:prior.file+" · 이전 취합 원본"}]:[]),
    ...(manual?[{value:"manual",label:manual.name+(manual instanceof File?"":" · v"+manual.version)+" · 직접 선택"}]:[]),
    ...(mail?.files??[]).map(f=>({value:"mail:"+f.id,label:attachmentName(f)+" · 메일 첨부",expired:f.expired})),
    ...files.map(f=>({value:"chat:"+f.id,label:f.name+" · v"+f.version+" · 대화 첨부"})),
  ];
  // Suggestions track the selected letter and file. A manual edit wins when
  // switching between a file and an email, including changing the attachment.
  const title=editedTitle??(mail?.title||previous?.title||(selected??source)?.name.replace(/\.hwpx$/i,"")||"");
  const [clock,setClock]=useState(saved?.clock??"16:00");
  const deadline=editedDeadline??mail?.deadline??(weeklyToday?firstThursday(weeklyToday):"");
  const excluded=new Set(plan?.excluded?.map(agency));
  const matched=mail?.recipients.filter(r=>excluded.has(agency(r.name)))??[];
  const listed=editedRecipients??mail?.recipients.map(r=>excluded.has(agency(r.name))?{...r,name:""}:r)??[];
  const recipients=mappings(listed);
  // Match against the original recipients so renaming a recipient doesn't
  // put their old name back into the additional agencies field.
  const inMail=new Set(mail?.recipients.map(r=>agency(r.name)));
  const requested=plan?.names.map(agency)??[];
  const text=editedNames??requested.filter(n=>!inMail.has(n)).join("\n");
  const reselect=choice==="manual"&&!manual?saved?.reselect:undefined;
  const dirty=!reuse&&!plan&&!!(manual||mail||reselect||editedTitle||editedDeadline||text||openAi||choice&&choice!==defaultForm);
  const [confirmed,confirmNames]=useState(()=>new Set<string>(saved?.confirmed??[]));
  const [storageFailed,setStorageFailed]=useState(false);
  useEffect(()=>{
    if(plan||reuse)return;
    const stored=draft.save(dirty?{choice,manual,mail,contacts,prior,editedRecipients,editedTitle,editedDeadline,text,confirmed:[...confirmed],openAi,clock,reselect,requestId:requestId.current}:undefined);
    setStorageFailed(!weeklyToday && dirty && !stored && !mail && !initialProvider);
  },[weeklyToday,plan,reuse,draft,dirty,choice,manual,mail,contacts,prior,editedRecipients,editedTitle,editedDeadline,text,confirmed,openAi,clock,reselect,initialProvider]);
  const [localDay,updateDay]=useState(()=>koreanToday());
  const today=weeklyToday||localDay;
  useEffect(()=>{
    const refresh=()=>updateDay(koreanToday());
    const timer=setInterval(refresh,30000);
    window.addEventListener("focus",refresh);
    return ()=>{clearInterval(timer);window.removeEventListener("focus",refresh);};
  },[]);
  const past=!!deadline&&deadline<today;
  const holiday=dayOff(deadline);
  const suggested=nextBusinessDay(!deadline||past?today:deadline);
  const entries=text.split(/\r?\n/).map(agency).filter(Boolean);
  const pending=text.includes("\t")||entries.some(name=>!confirmed.has(name)&&structured(name));
  const issue=pending?bracketError(text):"";
  function reviewInput(){
    // Preserve quoted CSV names containing literal separators on later edits.
    const paste=text.split(/\r?\n/).map(line=>confirmed.has(agency(line))?
      '"'+agency(line).replaceAll('"','""')+'"':line).join("\n");
    openRoster({paste,typed:true});
  }
  const lines=[...recipients.map(r=>r.name),...entries];
  const unique=new Set<string>(),duplicates=new Set<string>();
  for(const name of lines){
    if(unique.has(name))duplicates.add(name);
    unique.add(name);
  }
  const names=[...unique];
  const addressBook=Object.fromEntries(names.filter(name=>contacts.has(name)).map(name=>[name,[...contacts.get(name)!]]));
  const expected=plan?.count??(!plan?.rosterSource&&requested.length?new Set(requested).size:undefined);
  const withoutMail=plan?.mail&&!mail;
  const startMailbox=withoutMail?{...mailbox,connect:()=>{
    resume(mailbox.works?.generation);return mailbox.connect();
  }}:mailbox;
  const stale=staleSelection(mailbox,mail);
  const missing=[!source&&!selected&&!previous&&"원본 HWPX",!title.trim()&&"취합명",!deadline&&"제출 기한",weeklyToday&&!clock&&"제출 시각",!names.length&&"대상 기관"].filter(Boolean);
  const [pendingContacts,stageContacts]=useState(false);
  const ready=!pending&&!pendingContacts&&!stale&&!past&&!missing.length;
  const hint=issue?"괄호를 고친 뒤 수신처를 확인하세요.":pending?"입력한 수신처를 확인한 뒤 반영하세요.":pendingContacts?"입력한 이메일을 확인해 명단에 추가하거나 비워 주세요.":missing[0]==="원본 HWPX"?"작성에 사용할 HWPX를 선택하세요.":
    missing[0]==="대상 기관"?(weeklyToday?"제출할 담당자나 부서를 한 줄씩 입력하세요.":"대상 기관을 선택하거나 붙여 넣으세요.") :
    missing.length?missing[0]+"을 입력해 주세요.":
    mail?"기존 회신부터 자동으로 모읍니다. 요청 메일은 다시 보내지 않습니다.":
    weeklyToday?"전용 링크 "+names.length+"개를 만듭니다. 시작 후 각 담당자에게 자기 링크만 보내세요.":
      names.length+"곳의 작성 링크를 만듭니다. "+(Object.keys(addressBook).length&&mailbox.works?.available?
      "시작 후 받는 사람을 확인해야 발송됩니다.":"시작 후 기관별 링크를 복사해 전달하세요.");
  function loadMail(item?:Sent){
    requestId.current="";browse(null);fail("");setMail(item);revise(undefined);
    if(!editedTitle?.trim())rename(undefined);
    if(!editedDeadline)due(undefined);
    // Keep a plan's exact chat edition, but never substitute it for an
    // unavailable email form. Manual starts keep the sent attachment default.
    if(choice==="manual"||previous)return;
    if(!item){chooseSource(defaultForm);return;}
    const available=item.files.filter(f=>!f.expired);
    if(plan&&choice.startsWith("chat:")&&available.length){
      if(available.length>1||mail&&mail.id!==item.id)chooseSource("");
      return;
    }
    chooseSource(available.length===1?"mail:"+available[0].id:"");
  }
  function choose(file:File|Doc){
    select(false);fail("");requestId.current="";
    if(!/\.hwpx$/i.test(file.name)||(file instanceof File&&!file.size)){
      pick(undefined);chooseSource("");
      fail("내용이 있는 HWPX 파일을 선택하세요.");return;
    }
    if(!editedTitle?.trim())rename(undefined);
    if(!(file instanceof File)&&files.some(f=>f.id===file.id)){
      chooseSource("chat:"+file.id);return;
    }
    pick(file);
    chooseSource("manual");
  }
  async function submit(){
    if(!ready||busy)return;
    if(!weeklyToday&&deadline<koreanToday()){updateDay(koreanToday());return;}
    if(Array.from(title.trim()).length>200){fail("취합명을 200자 이내로 입력해 주세요.");return;}
    lock(true);fail("");
    const form=new FormData();
    form.set("requestId",plan?.requestId||(requestId.current ||= crypto.randomUUID()));
    if(!plan&&!reuse)draft.save({choice,manual,mail,contacts,prior,editedRecipients,editedTitle,editedDeadline,text,confirmed:[...confirmed],openAi,clock,requestId:requestId.current});
    form.set("title",title.trim());
    form.set("deadline",deadline);
    if(weeklyToday)form.set("weekly",JSON.stringify({time:clock}));
    form.set("names",JSON.stringify(names));
    if(Object.keys(addressBook).length)form.set("contacts",JSON.stringify(addressBook));
    if(mail)form.set("mail",JSON.stringify({id:mail.id,recipients}));
    if(selected)form.set("attachment",selected.id);
    else if(previous)form.set("previous",previous.id);
    else if(source instanceof File){
      form.set("file",source);
      const data=manifest(source);
      if(data&&!weeklyToday)form.set("manifest",data);
    }
    else if(source)form.set("source",source.id);
    try{done(await request(client,"/collections","POST",form),openAi);}
    catch(e){
      fail(selected?.expires?failure(e)+" 기한부 첨부의 만료 여부를 확인하거나 원본 HWPX를 직접 선택하세요.":failure(e));
    }
    finally{lock(false);}
  }
  function addRows(rows:{name:string;email:string}[],replace=false){
    requestId.current="";openRoster(undefined);fail("");
    const next=new Map(contacts);
    const additions=new Set<string>();
    const existing=replace?new Set(recipients.map(r=>r.name)):unique;
    for(const {name,email} of rows){
      const key=agency(name);
      if(!existing.has(key))additions.add(key);
      if(email)next.set(key,new Set([...(next.get(key)??[]),email]));
    }
    confirmNames(current=>new Set([...current,...[...additions].filter(structured)]));
    write([replace?"":text.trim(),...additions].filter(Boolean).join("\n"));
    setContacts(next);
    collapse(replace||!pending);
  }
  const hasSource=!!(source||selected||previous);
  const first=!hasSource&&!mail&&!plan&&!names.length&&!manual&&!prior&&!editedTitle&&!editedDeadline;
  const compact=!pending&&summarize&&names.length>0&&!mail?.recipients.length;
  const preview=names.slice(0,3).join(", ")+(names.length>3?" 외 "+(names.length-3)+"곳":"");
  const count=pending?<span>명단 확인 필요</span>:<span aria-live="polite">{names.length}{weeklyToday?"건":"곳"}{lines.length>names.length&&" · 중복 "+(lines.length-names.length)+"개 제외"}</span>;
  const merged=duplicates.size>0&&<small className="collection-duplicates">한 곳으로 합칠 기관명 · {[...duplicates].join(", ")}</small>;
  const extra=<><label>{weeklyToday?"제출할 담당자·부서":mail?.recipients.length?"추가 기관":"대상 기관"} {!mail?.recipients.length&&count}
    <textarea aria-invalid={!!issue} aria-describedby={issue?"roster-bracket-error":undefined} required={!recipients.length} aria-label={weeklyToday?"제출할 담당자·부서":"대상 기관"} value={text} onChange={e=>write(e.target.value)}
      onPaste={e=>{
        const paste=e.clipboardData.getData("text");
        if(structured(paste)||/[@\n]/.test(paste.trim())){
          e.preventDefault();openRoster({paste});
        }
      }}
      rows={text?3:1} placeholder={weeklyToday?"이름이나 부서명을 한 줄씩 입력하거나 명단을 붙여 넣으세요.":"기관명은 줄바꿈, 쉼표, 세미콜론으로 구분하세요. 괄호 안은 한 기관으로 봅니다."}/>
  </label>
    {issue&&<small id="roster-bracket-error" role="alert">{issue}</small>}
    {pending&&<button type="button" className="secondary" disabled={!!issue} onClick={reviewInput}>수신처 확인</button>}
  </>;
  const rosterActions=<div className="roster-actions">
    <button type="button" className="secondary" onClick={()=>setDirectory(true)}>주소록·수신처 그룹</button>
    <button type="button" className="secondary" onClick={()=>openRoster("previous")}>이전 취합 불러오기</button>
    <button type="button" className="secondary" onClick={()=>openRoster("document")}>공문·명단에서 가져오기</button>
  </div>;
  const reportOptions=<fieldset className="collection-mode" disabled={busy}>
          <legend>한 쪽 보고서</legend>
          <div>
            <label><input type="radio" name="report" aria-label="자동 집계" checked={!openAi} onChange={()=>configure(false)}/>
              <b>자동 집계</b></label>
            <label><input type="radio" name="report" aria-label="AI 한 쪽 작성" checked={openAi} onChange={()=>configure(true)}/>
              <b>AI 한 쪽 작성</b></label>
          </div>
          <small role="status">{openAi?"시작 후 모델과 전송 범위에 동의하면 AI가 제출 자료를 분석해 작성합니다.":"제출 현황과 수치를 정리합니다. AI 전송은 없습니다."}</small>
        </fieldset>;
  const sample=<section className="result-example" aria-label="가상 결과 미리보기">
            <strong>{openAi?"한 쪽 보고서":"기관별 합계"} · 가상 예시</strong>
            {openAi?<p>두 기관에서 교육 인원 25명을 신청했습니다. 동부 12명, 서부 13명으로 예산은 총 75만 원입니다.</p>:
              <table><thead><tr><th>기관</th><th>인원</th><th>예산</th></tr></thead>
              <tbody><tr><td>동부</td><td>12명</td><td>36만 원</td></tr><tr><td>서부</td><td>13명</td><td>39만 원</td></tr></tbody>
              <tfoot><tr><th>합계</th><td>25명</td><td>75만 원</td></tr></tfoot></table>}
          </section>;
  const mailOptions=!!mail&&!weeklyToday&&!first;
  const unnamed=recipients.filter(r=>r.name===r.email).length;
  if(roster&&!mailPicker)return <RosterPicker source={roster} existing={typeof roster==="object"&&roster.typed?new Set(recipients.map(r=>r.name)):unique} client={client} files={files} excluded={excluded}
      hasForm={!!(source||selected||previous)} close={()=>openRoster(undefined)}
      apply={({rows,previous:old})=>{
        addRows(rows,typeof roster==="object"&&!!roster.typed);
        if(old&&!source&&!selected&&!previous){setPrior(old);chooseSource("previous");}
      }}/>;
  return <>
    <form className={"collection-create collection-setup"+(plan?" from-chat":"")+(first?" pick-first":"")} onSubmit={e=>{e.preventDefault();void submit();}}>
      <div className="panel-body">
    <div className="collection-stages"><span aria-current={first?"step":undefined}>① 서식 선택</span> → <span aria-current={!first&&!!(missing.length||past)?"step":undefined}>② 항목·기관 설정</span> → <span aria-current={!first&&!missing.length&&!past?"step":undefined}>③ 취합 시작</span>
      {!weeklyToday&&first&&<small>결과 예시 · 자동 집계는 기관별 인원과 합계 표를, AI 한 쪽 작성은 주요 결과와 후속 조치를 담은 초안을 제공합니다.</small>}
    </div>
        <div className="collection-tools">
          <Back home={home} disabled={busy}/>
          {dirty&&<button type="button" className="collection-more" disabled={busy} onClick={discard}>작성 내용 지우기</button>}
          <MailStart mailbox={startMailbox} busy={busy} label={mail?"요청 메일 변경":"요청 메일 선택"} pick={browse}/>
        </div>
        <fieldset disabled={busy} onChange={()=>{requestId.current="";}}>
          {storageFailed?<small role="alert">기기에 임시 저장하지 못했습니다. 새로고침하면 작성 내용이 사라집니다.</small>:dirty&&<small className="collection-saving">{weeklyToday?"이번 창의 목록에서 돌아오면 이어서 작성할 수 있습니다.":mail||initialProvider?"목록에 다녀와도 유지됩니다. 새로고침하면 메일 요청은 초기화됩니다.":manual instanceof File?"임시 저장됨 · 새로고침 후 기기 파일은 다시 선택하세요.":"이 탭에 임시 저장됨"}</small>}
          {reselect&&<small role="status">기기에서 ‘{reselect}’ 파일을 다시 선택하세요.</small>}
          {choice.startsWith("chat:")&&!source&&<small role="status">이전 대화의 첨부가 없습니다. 원본을 다시 선택하세요.</small>}
          {withoutMail&&<div className="collection-plan-note" role="status">
            {mailbox.enabled?"보낸 요청 메일을 고르면 받는 사람을 채우고, 취합을 시작할 때 기존 회신도 확인합니다.":
              mailbox.error?<>{mailbox.error} <button type="button" className="collection-more" onClick={mailbox.refresh}>다시 확인</button></>:
              "현재 메일을 연결할 수 없습니다. 작성 링크로 먼저 취합할 수 있습니다."}
          </div>}
          {mail&&<div className="collection-request">
            <strong>{mail.title||"제목 없는 요청 메일"}</strong>
            <button className="collection-more" type="button" onClick={()=>loadMail()}>선택 해제</button>
            {stale?<small role="alert">{stale}</small>:<small>취합을 시작하면 지금까지 온 회신과 이후 회신을 자동으로 확인합니다.</small>}
          </div>}
          {mailOptions&&reportOptions}
          {first?<div className="collection-intro">
            <h3>{weeklyToday?"매주 사용할 주간업무보고 서식을 골라 주세요":"기관에 보낼 한글 서식을 골라 주세요"}</h3>
            <p>{weeklyToday?"한글(HWPX) 원본은 그대로 두고 담당자나 부서마다 전용 작성 링크를 만듭니다.":"HWPX 원본은 그대로 두고 기관마다 작성할 사본을 만듭니다."}</p>
          </div>:<strong className="source-heading">원본 HWPX</strong>}
          {!weeklyToday&&<details open><summary>서식 작성 시 유의사항</summary><ul>
            <li>실적이 없으면 <b>0</b>을 입력하세요.</li>
            <li>조사 대상이 아니면 <b>해당 없음</b>을 입력하세요.</li>
            <li>서식의 숫자도 집계됩니다. 예시는 행 첫 칸에 <b>예시</b> 또는 숫자 앞에 <b>예:</b>를 표시하세요.</li>
          </ul><a href={exampleForm} download="교육 신청 현황 예시.hwpx">예시 서식 내려받기 (HWPX)</a></details>}
          <input ref={picker} hidden type="file" aria-label="원본 HWPX 선택" accept=".hwpx" onChange={e=>{
            const file=e.target.files?.[0];e.target.value="";if(file)choose(file);
          }}/>
          <div className="collection-source">
            {options.length>1||(!!options.length&&!source&&!selected&&!previous)?
              <select aria-label={mail?.files.length?"메일 첨부 서식":"대화에 첨부한 서식"} value={source||selected||previous?choice:""}
                onChange={e=>{fail("");chooseSource(e.target.value);}}>
                <option value="">원본으로 쓸 HWPX 선택</option>
                {options.map(o=><option key={o.value} disabled={o.expired} value={o.value}>{o.label}</option>)}
              </select>:
              options.length===1?<b><Icon name="file"/><span>{options[0].label.replace(/ · 직접 선택$/,"")}</span>{options[0].value==="manual"&&<span className="source-method"> · 직접 선택</span>}</b>:null}
            {mail&&!mail.files.length&&!source&&!previous&&<small>메일에 HWPX가 없어 직접 선택해야 합니다.</small>}
            {mail?.files.some(f=>f.expired)&&<small>만료된 첨부는 사용할 수 없습니다. 다른 첨부나 원본 HWPX를 선택하세요.</small>}
            {plan&&choice.startsWith("chat:")&&mail?.files.some(f=>!f.expired)&&
              <small>대화에 첨부한 서식을 선택했습니다. 메일 첨부 서식으로 바꿀 수 있습니다.</small>}
            {!weeklyToday&&formAgent&&<button type="button" className="secondary" onClick={()=>formAgent(undefined,[],choose)}>내 서식·공유 서식</button>}
            {!weeklyToday&&formAgent&&source instanceof File&&<button type="button" className="secondary" onClick={()=>formAgent(source,[],choose,true)}>작성 칸 확인·배포용 사본 만들기</button>}
            <button type="button" className="secondary" onClick={()=>picker.current?.click()}><Icon name="clip" size={16}/>기기에서 선택</button>
            <button type="button" className="secondary" onClick={()=>select(true)}><Icon name="folder" size={16}/>문서함에서 선택</button>
          </div>
          {source&&!(source instanceof File)&&<ReuseNotice key={source.id} file={source} read={read}/>}
          {!first&&<>
          <div className="collection-fields">
            <label>취합명<input required aria-label="취합명" value={title} onChange={e=>rename(e.target.value)} placeholder="파일명으로 제안합니다"/></label>
            <div className="collection-due">
              <label>제출 기한<span className="due-date">
                <input type="date" lang="ko-KR" required aria-label="제출 기한" min={today} max="9999-12-31" aria-invalid={past}
                aria-describedby={past||holiday?"due-hint":undefined} value={deadline} onChange={e=>{due(e.target.value);fail("");}}/>
                <span aria-hidden="true">{deadline?deadline.replace(/^(\d+)-(\d+)-(\d+)$/,"$1년 $2월 $3일"):"연도 · 월 · 일"}</span></span></label>
              {suggested&&<button className="collection-more" type="button" onClick={()=>{requestId.current="";due(suggested);fail("");}}>
                다음 영업일 {Number(suggested.slice(5,7))}/{Number(suggested.slice(8))}
              </button>}
              {past?<small role="alert" id="due-hint">이미 지난 날짜입니다. 한국시간 기준 오늘부터 선택하세요.</small>:
                holiday&&<small role="status" id="due-hint">{holiday}입니다. 제출 일정을 확인하세요.</small>}
            </div>
          </div>
          {weeklyToday&&<WeeklyTime deadline={deadline} time={clock} edit={setClock}/>}
          {plan?.deadline&&mail?.deadline&&plan.deadline!==mail.deadline&&deadline===plan.deadline&&
            <div className="collection-plan-note">대화와 메일의 기한이 달라 대화의 날짜를 적용했습니다.
              <button type="button" className="collection-more" onClick={()=>due(mail.deadline)}>메일 기한 {mail.deadline} 적용</button>
            </div>}
          {compact&&<button type="button" className="roster-summary" onClick={()=>collapse(false)}>
            <span><b>{weeklyToday?"제출할 담당자·부서":"대상 기관"} {count}</b><small>{preview}</small></span>
            <span>추가·수정 <Icon name="right" size={15}/></span>
          </button>}
          {!mail?.recipients.length&&!weeklyToday&&rosterActions}
          {!weeklyToday&&!mail?.recipients.length&&<Contacts pending={stageContacts} client={client} mailbox={mailbox} apply={addRows} existing={new Set(Object.values(addressBook).flat().map(x=>x.toLowerCase()))}/>}
          {!!Object.keys(addressBook).length&&<div className="contact-list">
            {Object.entries(addressBook).map(([name,emails])=>emails.map(email=>
              <span className="contact-chip" key={name+"-"+email}>{name} · {email}
                <button type="button" aria-label={email+" 주소 삭제"} onClick={()=>{
                  const next=new Map(contacts),rows=new Set(emails);
                  rows.delete(email);
                  if(rows.size)next.set(name,rows);else next.delete(name);
                  setContacts(next);requestId.current="";
                }}>×</button></span>))}
            <small>메일 주소 포함 {Object.keys(addressBook).length}곳 ·
            <button type="button" className="collection-more" onClick={()=>{setContacts(new Map());requestId.current="";}}>주소 제외</button> · 주소를 삭제해도 대상 기관은 유지됩니다.</small></div>}
          {matched.length>0&&!editedRecipients&&<small className="collection-plan-count" role="status">
            대화에서 제외한 {Array.from(new Set(matched.map(r=>r.name))).join(", ")}의 기관명은 비워 뒀습니다. 대상 기관을 펼쳐 바꿀 수 있습니다.
          </small>}
          {mail?.recipients.length?<details className="collection-roster" key={mail.id}>
            <summary>대상 기관 {count} · 확인 및 추가{merged}</summary>
            {rosterActions}
            <Recipients items={listed} duplicates={duplicates} change={revise}/>
            {extra}
          </details>:<div hidden={compact}>{extra}{merged}
            {!pending&&!compact&&names.length>0&&<button type="button" className="collection-more" onClick={()=>collapse(true)}>명단 접기</button>}
          </div>}
          {weeklyToday&&!compact&&!mail?.recipients.length&&<details>
            <summary>주소록·이전 취합·공문에서 명단 가져오기</summary>{rosterActions}
          </details>}
          {expected!==undefined&&expected!==names.length&&<small className="collection-plan-count" role="status">
            대화에서 요청한 대상은 {expected}곳, 현재 명단은 {names.length}곳입니다. {mail?.recipients.length?"대상 기관을 펼쳐 명단을 확인하세요.":
              withoutMail&&mailbox.enabled?"요청 메일을 고르거나 명단을 입력하세요.":"명단을 확인해 주세요."}
          </small>}
          {unnamed>0&&<small>받는 사람 {unnamed}명의 메일 주소가 기관명으로 표시됩니다. 대상 기관을 펼쳐 수정할 수 있습니다.</small>}
          </>}
        </fieldset>
        {!first&&<>
        {weeklyToday?<details className="weekly-report-option">
          <summary>별도 한 쪽 보고서 · {openAi?"AI 작성 설정":"자동 집계"}</summary>
          <small>과·국·실·기관의 주간계획 초안은 취합을 시작한 뒤 ‘자동 작성 예약’에서 설정하세요.</small>
          {reportOptions}{sample}
        </details>:<>{!mailOptions&&reportOptions}{sample}</>}
        {composer?.text.trim()&&<details className="collection-draft">
          <summary>{plan?"대화에서 요청한 내용":"입력한 요청 확인"}</summary>
          <p>{composer.text}</p>
          <small>{!plan&&"대화 입력창에 그대로 남습니다. "}보고 지침으로 자동 전송되지 않습니다.</small>
        </details>}
        </>}
        {first&&error&&<div role="alert">{error}</div>}
      </div>
      {!first&&<div className="setup-footer">
        <div>
          <small>링크를 아는 사람은 누구나 제출할 수 있습니다. {weeklyToday?"상세에서 암호를 설정할 수 있습니다.":"기관 상세에서 암호 설정·중지가 가능합니다."}</small>
          {error?<div role="alert">{error}</div>:<small>{hint}</small>}
        </div>
        <button className="primary" disabled={!ready||busy}>{busy?names.length+"곳의 작성본과 링크를 만드는 중…":weeklyToday?"주간보고 시작":withoutMail?"메일 없이 시작":"취합 시작"}</button>
      </div>}
    </form>
    {mailPicker&&<MailPicker key={mailPicker==="works"?mailbox.works?.generation:mailPicker} client={client} provider={mailPicker} mailbox={mailbox}
      choose={loadMail} close={()=>provider===undefined&&!saved&&!plan?home():browse(null)}/>}
    {directory&&<Directory key={mailbox.works?.generation} client={client} mailbox={mailbox} excluded={excluded}
      current={names.flatMap(name=>[...new Set([...(contacts.get(name)??[]),...recipients.filter(r=>r.name===name).map(r=>r.email)])]
        .map(email=>({name,email})).concat(!contacts.has(name)&&!recipients.some(r=>r.name===name)?[{name,email:""}]:[]))}
      close={()=>setDirectory(false)} apply={rows=>{addRows(rows);setDirectory(false);}}/>}
    {selecting&&<LibraryPicker read={read} spaces={spaces} choose={choose} close={()=>select(false)}/>}
  </>;
}
