import {useEffect,useRef,useState} from "react";
import {Icon,Modal} from "./ui";
import {request} from "./Teams";
import {dayOff,koreanToday,nextBusinessDay} from "./collectionDates";
import type {Template,collectionDrafts} from "./collectionDraft";
import type {Doc} from "./chatTypes";
import {useLibraryPages} from "./libraryPages";
import {workspaceTitle} from "./workspace";
import type {Board,Props} from "./Collections";
import {MailPicker,Recipients,agency,attachmentName,failure,mappings,staleSelection,type Sent} from "./CollectionMail";
import {MailStart,type Mailbox,type Provider} from "./WorksMail";
import "./CollectionCreate.css";

export function Back({home,disabled}:{home:()=>void;disabled?:boolean}){
  return <button className="collection-back" type="button" disabled={disabled} onClick={home}><Icon name="right" size={16}/>취합 목록</button>;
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

export function Create({client,spaces,read,home,done,busy,lock,mailbox,initialProvider,composer,draft,discard}:Props & {
  mailbox:Mailbox;initialProvider?:Provider;discard:()=>void;draft:ReturnType<typeof collectionDrafts>;
  home:()=>void;done:(result:Board,openAi:boolean)=>void;busy:boolean;lock:(pending:boolean)=>void;
}){
  const picker=useRef<HTMLInputElement>(null);
  const [selecting,select]=useState(false);
  const files=composer?.files??[];
  const defaultForm=files.length===1?"chat:"+files[0].id:"";
  const [saved]=useState(()=>draft.current);
  const [manual,pick]=useState<File|Template|undefined>(saved?.manual);
  const [choice,chooseSource]=useState(saved?.choice??(initialProvider?"":defaultForm));
  const [provider,browse]=useState<Provider|null>();
  const mailPicker=provider===undefined&&!saved?initialProvider:provider;
  const [mail,setMail]=useState<Sent|undefined>(saved?.mail);
  const [editedTitle,rename]=useState(saved?.editedTitle);
  const [editedDeadline,due]=useState(saved?.editedDeadline);
  const [openAi,configure]=useState(saved?.openAi??false);
  const [text,write]=useState(saved?.text??"");
  const [error,fail]=useState("");
  const requestId=useRef(saved?.requestId??"");
  // Resolve the exact selected edition against the active account. A missing
  // attachment must not silently fall back to another file or a newer edition.
  const selected=mail?.files.find(f=>"mail:"+f.id===choice&&!f.expired);
  const source=choice==="manual"?manual:files.find(f=>"chat:"+f.id===choice);
  const options:{value:string;label:string;expired?:boolean}[]=[
    ...(manual?[{value:"manual",label:manual.name+(manual instanceof File?"":" · v"+manual.version)+" · 직접 선택"}]:[]),
    ...(mail?.files??[]).map(f=>({value:"mail:"+f.id,label:attachmentName(f)+" · 메일 첨부",expired:f.expired})),
    ...files.map(f=>({value:"chat:"+f.id,label:f.name+" · v"+f.version+" · 대화 첨부"})),
  ];
  // Suggestions track the selected letter and file. A manual edit wins when
  // switching between a file and an email, including changing the attachment.
  const title=editedTitle??(mail?.title||(selected??source)?.name.replace(/\.hwpx$/i,"")||"");
  const deadline=editedDeadline??mail?.deadline??"";
  const reselect=choice==="manual"&&!manual?saved?.reselect:undefined;
  const dirty=!!(manual||mail||reselect||editedTitle||editedDeadline||text||openAi||choice&&choice!==defaultForm);
  const [storageFailed,setStorageFailed]=useState(false);
  useEffect(()=>{
    const stored=draft.save(dirty?{choice,manual,mail,editedTitle,editedDeadline,text,openAi,reselect,requestId:requestId.current}:undefined);
    setStorageFailed(dirty && !stored && !mail && !initialProvider);
  },[draft,dirty,choice,manual,mail,editedTitle,editedDeadline,text,openAi,reselect,initialProvider]);
  const [today,updateDay]=useState(()=>koreanToday());
  useEffect(()=>{
    const refresh=()=>updateDay(koreanToday());
    const timer=setInterval(refresh,30000);
    window.addEventListener("focus",refresh);
    return ()=>{clearInterval(timer);window.removeEventListener("focus",refresh);};
  },[]);
  const past=!!deadline&&deadline<today;
  const holiday=dayOff(deadline);
  const suggested=nextBusinessDay(!deadline||past?today:deadline);
  const recipients=mappings(mail?.recipients??[]);
  const lines=[...recipients.map(r=>r.name),...text.split(/\r?\n/).map(agency).filter(Boolean)];
  const unique=new Set<string>(),duplicates=new Set<string>();
  for(const name of lines){
    if(unique.has(name))duplicates.add(name);
    unique.add(name);
  }
  const names=[...unique];
  const stale=staleSelection(mailbox,mail);
  const missing=[!source&&!selected&&"원본 HWPX",!title.trim()&&"취합명",!deadline&&"제출 기한",!names.length&&"대상 기관"].filter(Boolean);
  const ready=!stale&&!past&&!missing.length;
  function loadMail(item?:Sent){
    requestId.current="";browse(null);fail("");setMail(item);
    if(!editedTitle?.trim())rename(undefined);
    if(!editedDeadline)due(undefined);
    // Only an explicit local/library choice survives switching requests.
    // A chat attachment is not a substitute for a missing or expired mail form.
    if(choice==="manual")return;
    if(!item){chooseSource(defaultForm);return;}
    const available=item.files.filter(f=>!f.expired);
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
    if(deadline<koreanToday()){updateDay(koreanToday());return;}
    if(Array.from(title.trim()).length>200){fail("취합명을 200자 이내로 입력해 주세요.");return;}
    lock(true);fail("");
    const form=new FormData();
    form.set("requestId",requestId.current ||= crypto.randomUUID());
    draft.save({choice,manual,mail,editedTitle,editedDeadline,text,openAi,requestId:requestId.current});
    form.set("title",title.trim());
    form.set("deadline",deadline);
    form.set("names",JSON.stringify(names));
    if(mail)form.set("mail",JSON.stringify({id:mail.id,recipients}));
    if(selected)form.set("attachment",selected.id);
    else if(source instanceof File)form.set("file",source);
    else if(source)form.set("source",source.id);
    try{done(await request(client,"/collections","POST",form),openAi);}
    catch(e){
      fail(selected?.expires?failure(e)+" 기한부 첨부의 만료 여부를 확인하거나 원본 HWPX를 직접 선택하세요.":failure(e));
    }
    finally{lock(false);}
  }
  const count=<span aria-live="polite">{names.length}곳{lines.length>names.length&&" · 중복 "+(lines.length-names.length)+"개 제외"}</span>;
  const merged=duplicates.size>0&&<small className="collection-duplicates">한 곳으로 합칠 기관명 · {[...duplicates].join(", ")}</small>;
  const extra=<label>{mail?.recipients.length?"추가 기관":"대상 기관"} {!mail?.recipients.length&&count}
    <textarea required={!recipients.length} aria-label="대상 기관" value={text} onChange={e=>write(e.target.value)}
      rows={mail?2:4} placeholder="기관명을 한 줄에 하나씩 붙여 넣으세요."/>
  </label>;
  const unnamed=recipients.filter(r=>r.name===r.email).length;
  return <>
    <form className="collection-create collection-setup" onSubmit={e=>{e.preventDefault();void submit();}}>
      <div className="panel-body">
        <div className="collection-tools">
          <Back home={home} disabled={busy}/>
          {dirty&&<button type="button" className="collection-more" disabled={busy} onClick={discard}>작성 내용 지우기</button>}
          <MailStart mailbox={mailbox} busy={busy} label={mail?"요청 메일 변경":"요청 메일 선택"} pick={browse}/>
        </div>
        <fieldset disabled={busy} onChange={()=>{requestId.current="";}}>
          {storageFailed?<small role="alert">기기에 임시 저장하지 못했습니다. 새로고침하면 작성 내용이 사라집니다.</small>:dirty&&<small className="collection-saving">{mail||initialProvider?"목록에 다녀와도 유지됩니다. 새로고침하면 메일 요청은 초기화됩니다.":manual instanceof File?"임시 저장됨 · 새로고침 후 기기 파일은 다시 선택하세요.":"이 탭에 임시 저장됨"}</small>}
          {reselect&&<small role="status">기기에서 ‘{reselect}’ 파일을 다시 선택하세요.</small>}
          {choice.startsWith("chat:")&&!source&&<small role="status">이전 대화의 첨부가 없습니다. 원본을 다시 선택하세요.</small>}
          {mail&&<div className="collection-request">
            <strong>{mail.title||"제목 없는 요청 메일"}</strong>
            <button className="collection-more" type="button" onClick={()=>loadMail()}>선택 해제</button>
            {stale?<small role="alert">{stale}</small>:<small>취합을 시작하면 지금까지 온 회신과 이후 회신을 자동으로 확인합니다.</small>}
          </div>}
          <strong>원본 HWPX</strong>
          <small>실적이 없으면 0, 조사 대상이 아니면 ‘해당 없음’을 입력하세요. 서식의 숫자도 그대로 제출하면 집계됩니다. 예시는 행 첫 칸에 ‘예시’ 또는 숫자 앞에 ‘예:’를 표시하세요.</small>
          <input ref={picker} hidden type="file" aria-label="원본 HWPX 선택" accept=".hwpx" onChange={e=>{
            const file=e.target.files?.[0];e.target.value="";if(file)choose(file);
          }}/>
          <div className="collection-source">
            {options.length>1||(!!options.length&&!source&&!selected)?
              <select aria-label={mail?.files.length?"메일 첨부 서식":"대화에 첨부한 서식"} value={source||selected?choice:""}
                onChange={e=>{fail("");chooseSource(e.target.value);}}>
                <option value="">원본으로 쓸 HWPX 선택</option>
                {options.map(o=><option key={o.value} disabled={o.expired} value={o.value}>{o.label}</option>)}
              </select>:
              options.length===1?<b><Icon name="file"/>{options[0].label}</b>:null}
            {mail&&!mail.files.length&&!source&&<small>메일에 HWPX가 없어 직접 선택해야 합니다.</small>}
            {mail?.files.some(f=>f.expired)&&<small>만료된 첨부는 사용할 수 없습니다. 다른 첨부나 원본 HWPX를 선택하세요.</small>}
            <button type="button" className="secondary" onClick={()=>picker.current?.click()}><Icon name="clip" size={16}/>기기에서 선택</button>
            <button type="button" className="secondary" onClick={()=>select(true)}><Icon name="folder" size={16}/>업무공간에서 선택</button>
          </div>
          <div className="collection-fields">
            <label>취합명<input required aria-label="취합명" value={title} onChange={e=>rename(e.target.value)} placeholder="파일명으로 제안합니다"/></label>
            <div className="collection-due">
              <label>제출 기한<input type="date" required aria-label="제출 기한" min={today} max="9999-12-31" aria-invalid={past}
                aria-describedby={past||holiday?"due-hint":undefined} value={deadline} onChange={e=>{due(e.target.value);fail("");}}/></label>
              {suggested&&<button className="collection-more" type="button" onClick={()=>{requestId.current="";due(suggested);fail("");}}>
                다음 영업일 {Number(suggested.slice(5,7))}/{Number(suggested.slice(8))}
              </button>}
              {past?<small role="alert" id="due-hint">이미 지난 날짜입니다. 한국시간 기준 오늘부터 선택하세요.</small>:
                holiday&&<small role="status" id="due-hint">{holiday}입니다. 제출 일정을 확인하세요.</small>}
            </div>
          </div>
          {mail?.recipients.length?<details className="collection-roster" key={mail.id}>
            <summary>대상 기관 {count} · 확인 및 추가{merged}</summary>
            <Recipients items={mail.recipients} duplicates={duplicates} change={recipients=>setMail({...mail,recipients})}/>
            {extra}
          </details>:<>{extra}{merged||<small>빈 줄과 중복된 기관명은 제외합니다.</small>}</>}
          {unnamed>0&&<small>받는 사람 {unnamed}명의 메일 주소가 기관명으로 표시됩니다. 대상 기관을 펼쳐 수정할 수 있습니다.</small>}
        </fieldset>
        <fieldset className="collection-mode" disabled={busy}>
          <legend>한 쪽 보고서</legend>
          <div>
            <label><input type="radio" name="report" aria-label="자동 집계" checked={!openAi} onChange={()=>configure(false)}/>
              <b>자동 집계</b><small>AI 전송 없이 제출 현황과 수치를 정리합니다.</small></label>
            <label><input type="radio" name="report" aria-label="AI 한 쪽 작성" checked={openAi} onChange={()=>configure(true)}/>
              <b>AI 한 쪽 작성</b><small>본문과 표를 분석해 주요 결과를 씁니다.</small></label>
          </div>
          {openAi&&<small role="status">취합 시작 후 ‘AI로 보낼 자료 확인’에서 모델과 전송 범위에 동의하면 작성을 시작합니다. 보고 지침은 선택 사항입니다.</small>}
        </fieldset>
        {composer?.text.trim()&&<details className="collection-draft">
          <summary>입력한 요청 확인</summary>
          <p>{composer.text}</p>
          <small>대화 입력창에 그대로 남습니다. 보고 지침으로 자동 전송되지 않습니다.</small>
        </details>}
      </div>
      <div className="collection-start">
        <div>
          <small>원본은 보존합니다. 기관별 링크를 아는 사람은 누구나 작성·제출할 수 있습니다. 전달 전 기관 상세에서 암호를 설정하거나 링크를 중지할 수 있습니다.</small>
          {error?<div role="alert">{error}</div>:missing.length>0&&<small>시작에 필요한 항목 · {missing.join(", ")}</small>}
        </div>
        <button className="primary" disabled={!ready||busy}>{busy?names.length+"곳의 작성본과 링크를 만드는 중…":"취합 시작"}</button>
      </div>
    </form>
    {mailPicker&&<MailPicker key={mailPicker==="works"?mailbox.works?.generation:mailPicker} client={client} provider={mailPicker} mailbox={mailbox}
      choose={loadMail} close={()=>provider===undefined&&!saved?home():browse(null)}/>}
    {selecting&&<LibraryPicker read={read} spaces={spaces} choose={choose} close={()=>select(false)}/>}
  </>;
}
