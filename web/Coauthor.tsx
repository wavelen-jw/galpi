import {defaults,expiryText,LinkOptions,Period,type LinkPolicy} from "./LinkOptions";
import {LiveEditorFrame} from "./LiveEditorFrame";
import {validJoinCode,inspectInvitation,lookup,prepareLiveFrame} from "./inviteStartup";
import {editorSandbox} from "./editorFrame";
import {connectionError,connectionTimedOut,LiveTiming} from "./liveTiming";
import {measureGuestEntry} from "./operations";
import {watchLiveFrame} from "./liveFrame";
import {useEditorFocus,useHostSave} from "./useHostSave";
import {InviteCopy} from "./InviteCopy";
import {SubmissionBar,syncIssue,type CollectionInfo,type SubmissionSession} from "./Submission";
import {createPortal} from "react-dom";
import {useEffect,useLayoutEffect,useRef,useState} from "react";
import {OneditHostClient,type State} from "onedit-live-sdk";
import {Icon,Modal,ServiceLabel} from "./ui";
import {teamLocation,LinkedDocuments,useLinkedDocuments,useLinkStatus,linkChanged,request,type TeamClient,type PanelTarget} from "./Teams";
import "./coauthor.css";

type Target={team:string;doc:string;panelTarget?:PanelTarget;receivedAt?:number};
export type JoinedDocument=Target & {account:string;clickedAt:number};
type Created=Target & {url:string;protected:boolean;policy:LinkPolicy;expires?:number};
// Only the authenticated creation / participation response includes a hint.
// A long pause on the invitation screen or a different host needs a fresh read.
export async function invitationPanel(client:TeamClient,target:Target,origin?:string,creating=false){
  const {team,doc:docId,panelTarget:hint,receivedAt}=target;
  if(hint&&origin&&hint.origin===origin&&hint.team===team&&hint.doc?.id===docId&&
     hint.doc.head&&(!creating||hint.owner)&&receivedAt!==undefined&&performance.now()-receivedAt<15000){
    return {...hint,checkTab:true};
  }
  const current=await request(client,"/"+team+"?focus="+docId);
  const doc=current.docs.find((d:PanelTarget["doc"])=>d.id===docId);
  if(!doc||!current.live||!current.panel||(creating&&!["owner","edit"].includes(current.role)))
    throw Error("공동편집 권한과 문서 상태를 확인해 주세요.");
  const panel:PanelTarget={...current.panel,team,doc,allowPrint:true,owner:current.role==="owner"};
  return panel;
}
function LinkScope({policy,expires}:{policy:LinkPolicy;expires?:number}){
  return <p>{policy.members?"로그인한 회원만":"회원과 게스트 모두"} {policy.role==="view"?"이 문서를 볼 수 있습니다.":"이 문서를 함께 편집하고 버전을 저장할 수 있습니다."}
    <br/><small>{expires!==undefined?expiryText(expires)+" · ":""}참여한 회원은 공동편집이 끝날 때까지 링크 없이 다시 열 수 있습니다.</small></p>;
}
function GuestInvitation({name,created}:{name:string;created:Created}){
  return <>
    <strong>{name}</strong>
    <LinkScope policy={created.policy} expires={created.expires}/>
    {created.protected&&<small>입장 암호는 링크와 별도로 전달하세요.</small>}
    <InviteCopy key={created.url} label="공동편집 초대 링크" url={created.url}/>
  </>;
}
// Keep the invitation in memory only, separate from editor requests and drafts.
const invitations=new WeakMap<PanelTarget,Created>();
const guestUrl=(result:{doc:string;token:string})=>location.origin+"/#join="+result.doc+"."+result.token;
type Recent=Target & {name:string;number:number;space:string;role:"owner"|"edit"};

function JoinByLink(){
  const [invalid,setInvalid]=useState(false);
  return <details className="join-by-link" onToggle={e=>{
    if(!e.currentTarget.open){e.currentTarget.querySelector("form")?.reset();setInvalid(false);}
  }}>
    <summary>초대 링크로 참여</summary>
    <form onSubmit={e=>{
      e.preventDefault();
      const form=e.currentTarget;
      const raw=String(new FormData(form).get("link")??"").trim();
      let url:URL;
      try{url=new URL(raw);}catch{setInvalid(true);return;}
      if(url.origin!==location.origin||url.protocol!==location.protocol||url.username||url.password||
        url.pathname!=="/"||url.search||!(teamLocation(url.hash)?.token||
          (url.hash.startsWith("#join=")&&validJoinCode.test(url.hash.slice(6))))){
        setInvalid(true);return;
      }
      window.open(location.origin+"/"+url.hash,"_blank","noopener,noreferrer");
      form.reset();
      setInvalid(false);
    }}>
      <label>초대 링크<input name="link" required maxLength={512} autoComplete="off" spellCheck={false}
        placeholder="받은 링크를 붙여넣으세요" onChange={()=>setInvalid(false)}/></label>
      <button className="secondary">새 탭에서 열기</button>
    </form>
    {invalid&&<small role="alert">이 온AI 서비스에서 발급한 공동편집 또는 회원 초대 링크를 확인하세요.</small>}
  </details>;
}

export function Coauthor({client,close,refresh,liveOrigin,blank,all}:{all:()=>void;blank?:boolean;liveOrigin?:string;client:TeamClient;close:()=>void;refresh:()=>void}){
  useEffect(()=>liveOrigin?prepareLiveFrame(liveOrigin,true):undefined,[liveOrigin]);
  const [upload,choose]=useState(!blank);
  const [file,setFile]=useState<File>();
  const [drag,highlight]=useState(false);
  const picker=useRef<HTMLInputElement>(null);
  function selectFiles(files:FileList){
    highlight(false);
    if(busy)return;
    const f=files[0];
    if(files.length!==1||!f.size||!/[.]hwpx$/i.test(f.name)||f.size>64*1024*1024){
      setFile(undefined);rename("");
      fail("64MB 이하의 HWPX 파일 한 개를 선택해 주세요.");return;
    }
    fail("");setFile(f);rename(f.name.slice(0,-5));
  }
  const otherTitle=useRef("");
  const [policy,configure]=useState(defaults);
  const [secret,setSecret]=useState("");
  function switchSource(next:boolean){
    if(upload===next)return;
    choose(next);highlight(false);rename(otherTitle.current);otherTitle.current=title;fail("");
  }
  const [title,rename]=useState("");

  const [rows,list]=useState<Recent[]>();
  const [error,fail]=useState("");
  const [busy,lock]=useState(false);
  const [created,remember]=useState<Created>();
  const linked=useLinkedDocuments(client,!created);
  const [protectedLink,protect]=useState(false);
  useEffect(()=>{
    let active=true;
    request(client,"/coauthor").then(items=>{if(active)list(items);})
      .catch(()=>{if(active)fail("최근 문서를 불러오지 못했습니다.");});
    return ()=>{active=false;};
  },[client]);
  async function enter(target?:Target,fields?:FormData){
    if(busy||!client.openPanel)return;
    const clickedAt=performance.now();
    lock(true);fail("");
    try{
      if(!target && fields){
        if(upload){
          if(!file)return;
          fields.set("file",file);fields.set("options",JSON.stringify(policy));
        }
        const saved=await request(client,upload?"/coauthor/upload":"/coauthor","POST",upload?fields:{
          title:String(fields.get("title")).trim(),guest:{...policy,password:protectedLink?fields.get("password"):undefined}
        });
        const made={team:saved.team,doc:saved.doc,url:guestUrl(saved),protected:protectedLink,policy,expires:saved.expires,
          panelTarget:saved.panelTarget,receivedAt:performance.now()};
        setSecret("");remember(made);refresh();return;
      }
      if(!target)return;
      const panel=await invitationPanel(client,target,liveOrigin,true);
      if("url" in target)invitations.set(panel,target as Created);
      await client.openPanel(panel,clickedAt);
      close();
    }catch(e){fail((e as Error).message);}
    finally{lock(false);}
  }
  return <Modal title="공동편집" variant="organize coauthor" close={()=>{if(!busy)close();}}>
    <div className="panel-body">
      {!created&&<JoinByLink/>}
      {!created&&<div className="recent-coauthor">
        <strong>최근 공동편집</strong>
        <button className="team-link" disabled={busy} onClick={all}>공유 문서함 전체 보기</button>
      </div>}
      {!created&&<div className="recent-docs">
      <LinkedDocuments items={linked.items.slice(0,5)} busy={busy} open={async target=>{
        if(busy||!client.openPanel)return;
        lock(true);fail("");
        try{await client.openPanel(target);close();}
        catch(e){fail((e as Error).message);}
        finally{lock(false);}
      }}/>
      {rows?.length===0&&!linked.items.length&&!linked.error&&<p>최근 공동편집 문서가 없습니다.</p>}
      {!!rows?.length&&<section><b>편집 가능한 문서</b>{rows.map(t=>
        <button key={t.doc} className="move-to" disabled={busy} onClick={()=>void enter(t)}>
          <Icon name="editor" size={17}/><span>{t.name}<small>{t.space!==t.name?t.space+" · ":""}v{t.number} · {t.role==="owner"?"관리자":"편집자"}</small></span>
        </button>)}</section>}
      </div>}
      {created?<div className="invite-ready">
        <h3>초대 링크를 만들었습니다</h3>
        <GuestInvitation name={title.trim().replace(/\.hwpx$/i,"")+".hwpx"} created={created}/>
        <div className="organize-actions">
          <button className="secondary" disabled={busy} onClick={()=>void enter(created)}>문서 열기</button>
        </div>
      </div>:
      <form onSubmit={e=>{e.preventDefault();void enter(undefined,new FormData(e.currentTarget));}}>
        <div className="coauthor-guide" role="img" aria-label="문서를 준비하고 초대 링크를 보내 동료와 함께 편집하세요">
          <svg viewBox="0 0 324 56" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path opacity=".35" d="M87 28h34m-5-5 5 5-5 5m82-5h34m-5-5 5 5-5 5"/>
            <rect x="34" y="13" width="28" height="35" rx="4" fill="currentColor" opacity=".16"/>
            <path fill="var(--canvas)" d="M43 8h18l9 9v23a3 3 0 0 1-3 3H43a3 3 0 0 1-3-3V11a3 3 0 0 1 3-3Z"/>
            <path d="M60 9v10h9M47 26h16m-16 7h11"/>
            <circle cx="162" cy="28" r="24" fill="currentColor" opacity=".1"/>
            <g transform="rotate(-42 162 28)" strokeWidth="3.5">
              <rect x="141" y="20" width="24" height="16" rx="8"/>
              <rect x="159" y="20" width="24" height="16" rx="8" stroke="#60a5fa"/>
            </g>
            <rect x="254" y="9" width="32" height="38" rx="4" fill="var(--canvas)"/>
            <path d="M261 19h18m-18 7h12m-12 7h8"/>
            <path fill="#f5a54d" stroke="#f5a54d" d="m247 21 1 16 5-5 7-1Z"/>
            <path fill="currentColor" d="m281 30 3 16 4-6 7-2Z"/>
          </svg>
          <span>문서 준비</span><span>링크 공유</span><span>공동편집</span>
        </div>
        <fieldset disabled={busy}>
        <div className="coauthor-source">
          <button type="button" aria-pressed={upload} onClick={()=>switchSource(true)}>불러오기</button>
          <button type="button" aria-pressed={!upload} onClick={()=>switchSource(false)}>새 문서</button>
        </div>
        {upload&&<>
          <input ref={picker} hidden type="file" name="file" accept=".hwpx" aria-label="한글 파일 선택"
            onChange={e=>{if(e.target.files?.length)selectFiles(e.target.files);e.target.value="";}}/>
          <button className="coauthor-drop" type="button" data-drag={drag}
            onClick={()=>picker.current?.click()}
            onDragOver={e=>{e.preventDefault();e.stopPropagation();e.dataTransfer.dropEffect="copy";highlight(true);}}
            onDragLeave={()=>highlight(false)}
            onDrop={e=>{e.preventDefault();e.stopPropagation();selectFiles(e.dataTransfer.files);}}>
            <Icon name={file?"file":"folder"} size={23}/>
            <strong>{file?.name??"파일을 끌어 놓거나 클릭해 선택"}</strong>
            <small>{file?"파일 변경 · 원본은 그대로 유지":"HWPX 한 개 · 최대 64MB"}</small>
          </button>
        </>}
        {(!upload||file)&&<label>문서 제목<input name="title" value={title} onChange={e=>rename(e.target.value)} required maxLength={195} pattern=".*\S.*" placeholder="예시  1월 업무계획"/></label>}
        <LinkOptions value={policy} onChange={configure}/>
        <label className="with-password"><input type="checkbox" checked={protectedLink} onChange={e=>protect(e.target.checked)}/>입장 암호 설정</label>
        {protectedLink&&<label>입장 암호<input type="password" name="password" value={secret} onChange={e=>setSecret(e.target.value)} aria-describedby="guest-rule" required minLength={6} maxLength={64} autoComplete="new-password" placeholder="6자 이상 · 링크와 별도로 전달하세요"/></label>}
        {protectedLink&&<small id="guest-rule">앞뒤 공백 없이 6~64자를 입력하세요.</small>}
        </fieldset>
        {upload&&<small>HWP 파일은 한글에서 ‘다른 이름으로 저장’을 눌러 HWPX로 저장한 뒤 올려 주세요.</small>}
        <LinkScope policy={policy}/>
        <div className="organize-actions"><button className="primary" disabled={busy||!title.trim()||(upload&&!file)||(protectedLink&&(secret.length<6||secret.trim()!==secret))}>{busy?"준비 중…":"공동편집 링크 만들기"}</button></div>
      </form>}
      {error&&<p role="alert">{error}</p>}
      {linked.error&&<p role="alert">{linked.error}</p>}

    </div>
  </Modal>;
}

export function GuestLink({client,target}:{client:TeamClient;target:PanelTarget}){
  const [shown,show]=useState(false);
  const initial=invitations.get(target);
  const [role,chooseRole]=useState<LinkPolicy["role"]>(initial?.policy.role??"edit");
  const [links,setLinks]=useState<Partial<Record<LinkPolicy["role"],Created>>>(initial?{[initial.policy.role]:initial}:{});
  const [policy,configure]=useState(defaults);
  const [key,typeKey]=useState("");
  const [password,protect]=useState(false);
  const [replacing,replace]=useState(false);
  const [busy,lock]=useState(false);
  const [note,say]=useState("");
  const docPath="/"+target.team+"/docs/"+target.doc.id;
  const path=docPath+"/guest-link";
  const created=links[role];
  function forget(){
    if(invitations.get(target)?.policy.role===role)invitations.delete(target);
    setLinks(current=>({...current,[role]:undefined}));
  }
  const status=useLinkStatus(client,shown?docPath+"/guest-status/"+role:"",created?.url??"",busy,()=>{
    forget();replace(false);typeKey("");say("기존 링크가 만료되었거나 변경되었습니다.");
  });
  function cancelReplacement(){
    replace(false);typeKey("");protect(false);configure(defaults);
  }
  async function exclude(grantId:string,name:string){
    if(busy||!confirm(name+"님의 참여를 해제할까요? 이 계정은 공동편집 종료 전까지 링크로 다시 참여할 수 없습니다. 로그인 없는 게스트 접근도 막으려면 링크를 해제하세요."))return;
    lock(true);say("");
    try{
      await request(client,docPath+"/participants/"+encodeURIComponent(grantId),"DELETE");
      say(name+"님의 참여를 해제했습니다.");
    }catch(e){say((e as Error).message);}
    finally{lock(false);linkChanged();}
  }
  async function change(action:"create"|"remove"|"extend"){
    if(busy||!status)return;
    if(action==="create"&&status.active&&!confirm("이 권한의 링크를 교체할까요? 해당 게스트 연결이 종료됩니다."))return;
    lock(true);say("");
    try{
      if(action!=="create"){
        if(!status.linkId)return;
        await request(client,path+"/"+role+"/"+status.linkId,action==="remove"?"DELETE":"PUT",
          action==="extend"?{days:policy.days,until:policy.until}:undefined);
        if(action==="remove")forget();
        cancelReplacement();say(action==="remove"?"링크를 해제했습니다.":"기존 링크의 만료일을 변경했습니다.");return;
      }
      const result=await request(client,path,"POST",{...policy,role,password:password?key:undefined});
      const item={team:target.team,doc:target.doc.id,url:guestUrl(result),protected:password,policy:{...policy,role},expires:result.expires};
      invitations.set(target,item);
      setLinks(current=>({...current,[role]:item}));
      cancelReplacement();
    }catch(e){say(action==="extend"?"현재보다 늦은 만료일을 선택하고 링크 상태를 확인하세요.":(e as Error).message);}
    finally{lock(false);linkChanged();}
  }
  return <>
    <button className="icon-btn" aria-label="공동편집 링크" title="공동편집 링크" onClick={()=>show(true)}><Icon name="people" size={17}/></button>
    {shown&&createPortal(<Modal title="공동편집 링크" variant="organize coauthor" close={()=>{if(!busy){show(false);say("");cancelReplacement();}}}>
      <div className="panel-body">
        <div className="organize-actions">{(["edit","view"] as const).map(r=><button type="button" key={r}
          className={role===r?"primary":"secondary"} disabled={busy} aria-pressed={role===r}
          onClick={()=>{chooseRole(r);cancelReplacement();say("");}}>{r==="edit"?"편집 링크":"열람 링크"}</button>)}</div>
        {status?.active&&!replacing?<>
          {created?<GuestInvitation name={target.doc.name} created={{...created,expires:status.expires}}/>:
            <p>{status.members?"회원만":"게스트 참여 가능"} · {expiryText(status.expires)}<br/>기존 주소는 발급한 창에서만 복사할 수 있습니다.</p>}
          <button className="secondary" disabled={busy} onClick={()=>{configure({...defaults,members:!!status.members,download:!!status.download});protect(false);replace(true);}}>공동편집 링크 재발급</button>
          {status.expires&&<details><summary>유효기간 연장</summary>
            <form onSubmit={e=>{e.preventDefault();void change("extend");}}><Period value={policy} onChange={configure}/>
            <button disabled={busy} className="secondary">기존 링크 연장</button></form></details>}
          <p>이 링크를 해제하면 해당 게스트 연결이 종료됩니다. 참여한 회원은 아래에서 별도로 해제하세요.</p>
          <button className="danger" disabled={busy} onClick={()=>{if(confirm("이 링크를 해제하고 해당 게스트 연결을 종료할까요?"))void change("remove");}}>링크 해제</button>
        </>:status?<form onSubmit={e=>{e.preventDefault();void change("create");}}>
          <strong>{target.doc.name}</strong>
          <LinkOptions role={false} value={policy} onChange={configure}/>
          <label>입장 방식<select value={password?"protected":"open"} onChange={e=>protect(e.target.value==="protected")}>
            <option value="open">암호 없이 참여</option><option value="protected">암호 입력 후 참여</option>
          </select></label>
          {password&&<><label>입장 암호<input name="password" value={key} onChange={e=>typeKey(e.target.value)} type="password" autoComplete="new-password" required minLength={6} maxLength={64} aria-describedby="password-guide"/></label>
            <small id="password-guide">앞뒤 공백 없이 6~64자를 입력하세요.</small></>}
          <div className="organize-actions">
            {replacing&&<button type="button" disabled={busy} onClick={cancelReplacement}>취소</button>}
            <button className="primary" disabled={busy||(password&&(key.length<6||key.trim()!==key))}>{status.active?"링크 새로 만들기":"링크 만들기"}</button>
          </div>
        </form>:<p>{status===null?"링크 상태를 확인하지 못했습니다.":"상태 확인 중…"}</p>}
        {!!status?.participants?.length&&<section>
          <b>링크로 참여한 회원 {status.participants.length}명</b>
          {status.participants.map(m=><div className="team-bar team-member" key={m.grantId}>
            <span>{m.name} <small>{m.hint}</small></span>
            <button className="danger" disabled={busy} aria-label={m.name+"님 참여 해제"}
              onClick={()=>void exclude(m.grantId,m.name)}>참여 해제</button>
          </div>)}
        </section>}
        {note&&<p role="status">{note}</p>}
      </div>
    </Modal>,document.body)}
  </>;
}

type GuestAccess={room:string;credential:string;viewer:boolean;download:boolean;name:string};
type Entry={actions?:GuestAccess;origin:string;sessionId:string;sessionProof:string;timing:LiveTiming;collection?:CollectionInfo};
import {GuestForm} from "./FormIntake";
export function GuestPage({code,open,fill}:{code:string;fill:(account:string,auth:import("../scripts/form_lab/member").Invitation)=>void;open:(target:JoinedDocument)=>void}){
  const [info,describe]=useState<Awaited<ReturnType<typeof inspectInvitation>>>();
  const [needsPassword,requirePassword]=useState<boolean>();
  const [direct,only]=useState(false);
  const [uploadOnly,setUploadOnly]=useState(false);
  const [guestForm,submitForm]=useState<import("../scripts/form_lab/member").Invitation>();
  const [canFill,allowFill]=useState(false);
  const [collection,setCollection]=useState(false);
  const [account,setAccount]=useState<string>();
  const [entry,admit]=useState<Entry>();
  const [busy,lock]=useState(false);
  const [note,say]=useState("");
  const [doc,token]=code.split(".");
  useEffect(()=>{
    let active=true;
    let release:(()=>void)|undefined;
    inspectInvitation(code).then(v=>{
      if(!active)return;
      if(v.liveOrigin&&!v.password)release=prepareLiveFrame(v.liveOrigin,!!v.account);
      describe(v);setAccount(v.account);allowFill(!!v.form);setUploadOnly(!!v.uploadOnly);only(!!v.uploadOnly||!!v.replaced);setCollection(!!v.collection);requirePassword(v.password);
    }).catch(e=>{if(active)say(e.message);});
    return ()=>{active=false;release?.();};
  },[code]);
  async function join(fields:FormData){
    const clickedAt=performance.now();
    lock(true);say("");
    try{
      const result=await lookup({doc,token,...(account?{account}:{name:String(fields.get("name")).trim()}),
        password:fields.get("password")??""});
      if(account)open({team:result.team,doc:result.doc,panelTarget:result.panelTarget,
        receivedAt:performance.now(),account,clickedAt});
      else {
        const {entryPermit,...grant}=result;
        admit({...grant,timing:new LiveTiming(clickedAt,data=>measureGuestEntry(entryPermit,data))});
      }
    }
    catch(e){say((e as Error).message);}
    finally{lock(false);}
  }
  if(guestForm)return <GuestForm invitation={guestForm} close={()=>submitForm(undefined)}/>;
  if(entry)return <GuestEditor entry={entry} retry={()=>admit(undefined)}/>;
  return <main className="guest-page"><div className="organize coauthor">
    <strong><ServiceLabel/></strong><h2>{collection?"문서 취합":"공동편집"}</h2>
    {info&&<p>{info.role==="view"?"열람 전용":"편집 가능"} · {expiryText(info.expires)}</p>}
    {info?.members&&!account?<p>로그인한 회원만 참여할 수 있습니다.</p>:needsPassword!==undefined&&<form onSubmit={e=>{e.preventDefault();if(!direct)void join(new FormData(e.currentTarget));}}>
      {!account&&!direct&&<label>이름<input name="name" autoFocus required={!canFill} maxLength={10} placeholder="참여자에게 표시할 이름"/></label>}
      {needsPassword&&<label>입장 암호<input autoFocus={!!account} name="password" autoComplete="off" required minLength={6} maxLength={64} type="password"/><small>6~64자 입력 · 초대자에게 받은 암호를 입력하세요.</small></label>}
      <p>{uploadOnly?"배포 서식을 내려받아 PC에서 작성한 뒤 HWPX를 제출하세요.":direct?"새 배포판을 확인한 뒤 작성하세요.":collection?(account?"로그인한 계정으로 함께 작성하고 제출할 수 있습니다.":
        "로그인 없이 함께 작성하고 제출할 수 있습니다. 이름과 편집 내용은 다른 참여자에게 보입니다."):
        account?"로그인한 계정으로 참여합니다. 작업이 끝날 때까지 ‘공동편집’에서 이 문서를 다시 열 수 있습니다.":
        info?.role==="view"?"이름을 입력하면 로그인 없이 문서를 볼 수 있습니다.": "로그인 없이 참여합니다. 이름과 편집 내용은 다른 참여자에게 보입니다."}</p>
      {!direct&&<button className="primary" disabled={busy}>{busy?"입장 중…":"참여하기"}</button>}
      {canFill&&<div className="guest-form-entry"><button type="button" className="secondary" disabled={busy} onClick={e=>{
        const form=e.currentTarget.form!;
        if(!form.reportValidity())return;
        const auth={doc,token,password:String(new FormData(form).get("password")??"")};
        if(account)fill(account,auth);else submitForm(auth);
      }}>{uploadOnly?"PC 한/글 파일 제출":"서식 채우기로 작성"}</button>
        {!uploadOnly&&<small>빈 서식에서 개인 초안을 시작합니다. 공동편집 중인 내용은 가져오지 않으며 제출한 사본만 담당자에게 전달됩니다.</small>}</div>}
    </form>}
    {!account&&info&&<JoinAccount ready/>}
    {note&&!info&&<a href="/">온AI 홈으로 돌아가기</a>}
    {note?<p role="alert">{note}</p>:needsPassword===undefined&&<p>링크 확인 중…</p>}
  </div></main>;
}

function JoinAccount({ready}:{ready:boolean}){
  const [started,start]=useState(false);
  const [done,found]=useState(false);
  const [missing,miss]=useState(false);
  useEffect(()=>{
    if(!started||done)return;
    let active=true;
    const check=async()=>{
      if(document.hidden)return;
      try{
        const session=await fetch("/work/session",{cache:"no-store",redirect:"error"});
        if(session.ok&&(await session.json()).workspace&&active)found(true);
      }catch{/* keep the current guest tab */}
    };
    window.addEventListener("focus",check);
    const timer=setInterval(check,3000);
    void check();
    return ()=>{active=false;clearInterval(timer);window.removeEventListener("focus",check);};
  },[started,done]);
  if(done)return <button type="button" className="secondary" disabled={!ready} onClick={()=>location.reload()}>회원으로 이 문서 다시 열기</button>;
  return <div className="join-account">
    <a href="/#signup" target="_blank" rel="noopener noreferrer" onClick={()=>start(true)}>회원가입</a>
    <a href="/#login" target="_blank" rel="noopener noreferrer" onClick={()=>start(true)}>로그인</a>
    {started&&<button type="button" onClick={async()=>{
      try{const s=await (await fetch("/work/session",{cache:"no-store"})).json();if(s.workspace){found(true);return;}}catch{/* 로그인 확인을 다시 시도할 수 있습니다. */}
      miss(true);
    }}>로그인 확인</button>}
    {missing&&<small>새 탭에서 로그인 후 다시 확인하세요.</small>}
  </div>;
}

function GuestEditor({entry,retry}:{entry:Entry;retry:()=>void}){
  const frame=useRef<HTMLIFrameElement>(null);
  const [attempt,setAttempt]=useState(0);
  const [failed,setFailed]=useState(false);
  const startupBudget=useRef(0);
  const [note,say]=useState("공동 문서를 여는 중…");
  const [submission,bind]=useState<SubmissionSession>();
  const [online,setOnline]=useState(false);
  const [synced,setSynced]=useState(false);
  const [confirmed,confirmPoint]=useState("");
  const [position,movePoint]=useState("");
  const [hint,setHint]=useState("");
  const [working,setWorking]=useState(false);
  const [comment,write]=useState<string>();
  const [submitted,finish]=useState(false);
  const [leaving,leave]=useState(false);
  const host=useRef<OneditHostClient|undefined>(undefined);
  const sending=useRef(false);
  const access=entry.actions;
  async function action(operation:"download"|"save"|"comment"){
    const client=host.current;
    if(!client||sending.current||!access||!online||(!synced&&!access.viewer))return;
    sending.current=true;setWorking(true);setHint("");
    try{
      const state=await client.request("getState",{}),live=state.live;
      if(!live||live.room!==access.room||live.status!=="online"||(!access.viewer&&syncIssue(state))){
        setHint("동기화 후 다시 시도하세요.");return;
      }
      const {generation,edition,head,revision}=live;
      const stamp=JSON.stringify([generation,edition,head,revision]);
      if(operation==="save"&&confirmed===stamp){setHint("변경사항이 모두 저장되었습니다.");return;}
      const res=await fetch("/work/guest/document",{method:"POST",redirect:"error",referrerPolicy:"no-referrer",
        headers:{"Content-Type":"application/json"},body:JSON.stringify({operation,room:access.room,credential:access.credential,
          sessionId:entry.sessionId,generation,edition,head,revision,text:operation==="comment"?comment?.trim():undefined})});
      if(!res.ok){
        setHint(res.status===409?"공동 작업본이 변경됐습니다. 다시 시도하세요.":res.status===423?"제출이 마감되었습니다.":"링크 유효기간과 권한을 확인하세요.");return;
      }
      if(operation==="download"){
        const blob=await res.blob();
        if(!blob.size||blob.type!=="application/octet-stream")throw Error();
        const a=document.createElement("a");
        a.href=URL.createObjectURL(blob);a.download=access.name;a.click();
        setTimeout(()=>URL.revokeObjectURL(a.href),60000);
        setHint("현재 작업본을 내려받았습니다.");
      }else if(operation==="save"){
        const saved=await res.json();confirmPoint(stamp);
        setHint("v"+saved.number+" 저장됨"+(entry.collection?" · 제출은 별도입니다.":""));
      }else{write(undefined);setHint("의견을 등록했습니다.");}
    }catch{setHint("결과를 확인하지 못했습니다. 연결을 확인하세요.");}
    finally{sending.current=false;setWorking(false);}
  }
  useEditorFocus(frame,entry.origin,note==="동기화됨");
  useHostSave(frame,entry.origin,entry.sessionId,
    ()=>access&&!access.viewer?void action("save"):setHint(access?.viewer?"열람 전용입니다.":entry.collection?"작성 내용은 자동 동기화됩니다. 제출하려면 상단의 제출 버튼을 누르세요.":"게스트는 버전을 저장할 수 없습니다. 참여 회원에게 저장을 요청하세요."),
    ()=>setHint("이 초대 링크에서는 초대받은 문서만 열 수 있습니다."));
  useEffect(()=>{
    if(!hint)return;
    const timer=setTimeout(()=>setHint(""),6000);
    return ()=>clearTimeout(timer);
  },[hint]);
  useEffect(()=>()=>entry.timing.cancel(),[entry]);
  useLayoutEffect(()=>{
    // A collection can be online before its pending input is safe to submit.
    if(online)entry.timing.finish("success");
  },[entry,online]);
  useLayoutEffect(()=>{
    const el=frame.current;
    if(!el)return;
    let client:OneditHostClient|undefined,active=true;
    const timing=entry.timing;
    timing.begin(el,true);
    const fail=(message:string,timeout=false)=>{
      if(!active)return;
      timing.finish(timeout?"timeout":"error");
      // A port timeout alone cannot cancel an in-flight admission. Remove
      // only the unopened frame and return to the form for a fresh grant.
      if(!client)setFailed(true);
      say(client?message+" 초대 링크를 다시 열어 주세요.":message);
    };
    const stop=watchLiveFrame(el,entry.origin,{
      retry:attempt?undefined:()=>{say("편집기 준비 재시도 중…");setAttempt(1);},
      failed:fail,
      ready:async()=>{
        try{
          timing.blankReady();timing.start("bridgeMs");
          const options:Parameters<typeof OneditHostClient.connect>[2] & {liveSync:true}={
            sessionId:entry.sessionId, sessionProof:entry.sessionProof, permissions:entry.actions?.viewer?["read"]:["read","edit"],liveSync:true
          };
          const result=await OneditHostClient.connect(el,entry.origin,options);
          client=result.client;host.current=client;
          if(!active)return client.close();
          timing.start("syncMs");
          const session=entry.collection&&{saved:(point:{number:number;warning?:boolean})=>{if(!point.warning)finish(true);},lock:setWorking,
            collection:entry.collection,client,sessionId:entry.sessionId,url:"/work/guest/submission"
          };
          const update=(state:State)=>{
            if(!active)return;
            const status=state.live?.status;
            const ended=status==="revoked"||status==="ended"||status==="restored";
            if(status==="online")timing.start("displayMs");
            else if(ended||status==="error")timing.finish("error");
            setOnline(status==="online");
            const issue=entry.actions?.viewer?"":syncIssue(state);
            const live=state.live;
            movePoint(live?JSON.stringify([live.generation,live.edition,live.head,live.revision]):"");
            setSynced(status==="online"&&!issue);
            if(session)bind(ended?undefined:session);
            say(status==="online"?issue||"동기화됨":ended?"공동편집이 종료되었습니다.":"연결 확인 중…");
          };
          client.subscribe(e=>{if(e.state)update(e.state);});
          update(await client.request("getState",{}));
        }catch(error){
          if(connectionTimedOut(error))fail("공동 문서 연결 시간이 초과됐습니다.",true);
          else fail(connectionError(error));
        }
      },
    },startupBudget);
    return ()=>{active=false;stop();host.current=undefined;client?.close();};
  },[entry,attempt,failed]);
  if(failed)return <main className="guest-page"><div className="organize coauthor">
    <h2>{entry.collection?"문서 취합":"공동편집"}</h2><p role="status">{note}</p>
    <button className="primary" onClick={retry}>다시 참여</button>
  </div></main>;
  return <main className="guest-editor"><header className="editor-status">게스트 · {access?.viewer?"열람 전용":"공동편집"} <span role="status">{note==="동기화됨"&&hint?hint:note}</span></header>
    <div className="guest-tools">
      {access&&!access.viewer&&<>
        <button className="secondary" disabled={!synced||working||!!confirmed&&position===confirmed} onClick={()=>void action("save")}>정식 저장</button>
        <button className="secondary" disabled={!synced||working} onClick={()=>write("")}>의견 작성</button>
      </>}
      {access?.download&&<button className="secondary" disabled={!online||!synced||working} onClick={()=>void action("download")}>한글 파일 받기</button>}
      <JoinAccount ready={synced&&!working&&comment===undefined}/>
      <button className="secondary" disabled={working} onClick={()=>leave(true)}>나가기</button>
    </div>
    {comment!==undefined&&<Modal title="공유 문서 의견" close={()=>write(undefined)}><div className="panel-body">
      <p>작성한 의견은 최근 저장본에 남으며 문서 구성원에게 공개됩니다.</p>
      <textarea aria-label="의견" value={comment} maxLength={2000} onChange={e=>write(e.target.value)}/>
      <button className="primary" disabled={working||!comment.trim()||!synced} onClick={()=>void action("comment")}>의견 등록</button>
    </div></Modal>}
    {submission&&<SubmissionBar session={submission} disabled={!synced||working}/>}
    {(submitted||leaving)&&<Modal title={submitted?"제출 결과 확인":"공동편집 나가기"} close={()=>{leave(false);finish(false);}}>
      <div className="panel-body">
        <p>{submitted?"제출 결과와 보완 요청은 상단에서 확인하세요.":entry.collection?"작성본 저장과 제출은 별개입니다. 상단에서 제출 여부를 확인하세요.":"편집 내용은 공동 작업본에 동기화됩니다. 정식 저장은 별도입니다."}</p>
        <p>온AI에서 내 문서를 작성하고 동료에게 {entry.collection?"자료를 요청해":"공동편집을 제안해"} 보세요.</p>
        <JoinAccount ready={synced&&!working}/>
        <button className="secondary" onClick={()=>{leave(false);finish(false);}}>문서로 돌아가기</button>
        {leaving&&<button className="primary" disabled={working||(!synced&&online)} onClick={()=>{if(synced||confirm("동기화되지 않은 내용이 사라질 수 있습니다. 나갈까요?"))location.replace("/");}}>나가기</button>}
      </div></Modal>}
    <LiveEditorFrame key={attempt} frame={frame} retry={!!attempt} origin={entry.origin} sandbox={editorSandbox(false,true)}/>
  </main>;
}
