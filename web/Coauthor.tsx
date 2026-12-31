import {LiveEditorFrame} from "./LiveEditorFrame";
import {inspectInvitation,lookup,prepareLiveFrame} from "./inviteStartup";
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
import {LinkedDocuments,useLinkedDocuments,useLinkStatus,linkChanged,request,type TeamClient,type PanelTarget} from "./Teams";
import "./coauthor.css";

type Target={team:string;doc:string;panelTarget?:PanelTarget;receivedAt?:number};
export type JoinedDocument=Target & {account:string;clickedAt:number};
type Created=Target & {url:string;protected:boolean};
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
function LinkScope({protectedLink}:{protectedLink:boolean}){
  return <>
    <p>{protectedLink?"링크와 암호를 받은 사람은":"링크를 받은 사람은 누구나"} 이 문서만 함께 편집할 수 있습니다.
      {" "}회원은 첫 참여 후 링크 없이 다시 열 수 있고, 게스트는 이름을 입력해 참여합니다.</p>
    <small>공동편집을 종료하거나 링크를 해제할 때까지 유효합니다.{protectedLink&&" 암호는 따로 전달하세요."}</small>
  </>;
}
function GuestInvitation({name,url,protectedLink}:{name:string;url:string;protectedLink:boolean}){
  return <>
    <strong>{name}</strong>
    <LinkScope protectedLink={protectedLink}/>
    <InviteCopy key={url} label="공동편집 초대 링크" url={url}/>
  </>;
}
// Keep the invitation in memory only, separate from editor requests and drafts.
const invitations=new WeakMap<PanelTarget,Created>();
const guestUrl=(result:{doc:string;token:string})=>location.origin+"/#join="+result.doc+"."+result.token;
type Recent=Target & {name:string;number:number;space:string};

export function Coauthor({client,close,refresh,liveOrigin,blank}:{blank?:boolean;liveOrigin?:string;client:TeamClient;close:()=>void;refresh:()=>void}){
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
  const [secret,setSecret]=useState("");
  function switchSource(next:boolean){
    if(upload===next)return;
    choose(next);highlight(false);rename(otherTitle.current);otherTitle.current=title;fail("");
  }
  const [title,rename]=useState("");

  const [rows,list]=useState<Recent[]>([]);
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
          fields.set("file",file);
        }
        const saved=await request(client,upload?"/coauthor/upload":"/coauthor","POST",upload?fields:{
          title:String(fields.get("title")).trim(),guest:protectedLink?{password:fields.get("password")}:{}
        });
        const made={team:saved.team,doc:saved.doc,url:guestUrl(saved),protected:protectedLink,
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
      {created?<div className="invite-ready">
        <h3>초대 링크를 만들었습니다</h3>
        <GuestInvitation name={title.trim().replace(/\.hwpx$/i,"")+".hwpx"} url={created.url}
          protectedLink={created.protected}/>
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
        <label className="with-password"><input type="checkbox" checked={protectedLink} onChange={e=>protect(e.target.checked)}/>입장 암호 설정</label>
        {protectedLink&&<label>입장 암호<input type="password" name="password" value={secret} onChange={e=>setSecret(e.target.value)} aria-describedby="guest-rule" required minLength={6} maxLength={64} autoComplete="new-password" placeholder="6자 이상 · 링크와 별도로 전달하세요"/></label>}
        {protectedLink&&<small id="guest-rule">앞뒤 공백 없이 6~64자를 입력하세요.</small>}
        </fieldset>
        {upload&&<small>HWP 파일은 한글에서 ‘다른 이름으로 저장’을 눌러 HWPX로 저장한 뒤 올려 주세요.</small>}
        <LinkScope protectedLink={protectedLink}/>
        <div className="organize-actions"><button className="primary" disabled={busy||!title.trim()||(upload&&!file)||(protectedLink&&(secret.length<6||secret.trim()!==secret))}>{busy?"준비 중…":"공동편집 링크 만들기"}</button></div>
      </form>}
      {error&&<p role="alert">{error}</p>}
      {linked.error&&<p role="alert">{linked.error}</p>}
      <LinkedDocuments items={linked.items} busy={busy} open={async target=>{
        if(busy||!client.openPanel)return;
        lock(true);fail("");
        try{await client.openPanel(target);close();}
        catch(e){fail((e as Error).message);}
        finally{lock(false);}
      }}/>
      {!!rows.length&&!created&&<section><b>최근 공동 문서</b>{rows.map(t=>
        <button key={t.doc} className="move-to" disabled={busy} onClick={()=>void enter(t)}>
          <Icon name="editor" size={17}/><span>{t.name}<small>{t.space!==t.name?t.space+" · ":""}v{t.number}</small></span>
        </button>)}</section>}
    </div>
  </Modal>;
}

export function GuestLink({client,target}:{client:TeamClient;target:PanelTarget}){
  const [shown,show]=useState(false);
  const [key,typeKey]=useState("");
  const [password,protect]=useState(invitations.get(target)?.protected??false);
  const [url,setUrl]=useState(invitations.get(target)?.url??"");
  const [replacing,replace]=useState(false);
  const [busy,lock]=useState(false);
  const [note,say]=useState("");
  const docPath="/"+target.team+"/docs/"+target.doc.id;
  const path=docPath+"/guest-link";
  const status=useLinkStatus(client,shown?docPath+"/guest-status":"",url,busy,()=>{
    invitations.delete(target);setUrl("");replace(false);typeKey("");say("기존 링크가 해제되었거나 변경되었습니다.");
  });
  function cancelReplacement(){
    replace(false);typeKey("");protect(invitations.get(target)?.protected??false);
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
  async function change(fields?:FormData){
    if(busy||!status)return;
    if(fields&&status.active&&!confirm("기존 링크를 새 링크로 교체할까요? 기존 게스트 연결이 종료됩니다. 이미 참여한 회원은 계속 편집할 수 있습니다."))return;
    lock(true);say("");
    try{
      if(!fields){
        await request(client,path,"DELETE");invitations.delete(target);setUrl("");cancelReplacement();say("링크를 해제했습니다.");return;
      }
      const result=await request(client,path,"POST",{password:password?fields.get("password"):undefined});
      const url=guestUrl(result);
      invitations.set(target,{team:target.team,doc:target.doc.id,url,protected:password});
      cancelReplacement();setUrl(url);
    }catch(e){say((e as Error).message);}
    finally{lock(false);linkChanged();}
  }
  return <>
    <button className="icon-btn" aria-label="공동편집 링크" title="공동편집 링크" onClick={()=>show(true)}><Icon name="people" size={17}/></button>
    {shown&&createPortal(<Modal title="공동편집 링크" variant="organize coauthor" close={()=>{if(!busy){show(false);say("");cancelReplacement();}}}>
      <div className="panel-body">
        {url&&!replacing?<><GuestInvitation name={target.doc.name} url={url} protectedLink={password}/>
          <button className="secondary" disabled={busy||!status?.active} onClick={()=>replace(true)}>공동편집 링크 재발급</button>
        </>:<>
          <b className="guest-file">{target.doc.name}</b>
          <p className="guest-link-state" role="status">{status===undefined?"링크 상태를 확인하는 중…":
            status?.active?"사용 중인 링크가 있습니다. 새로 만들면 기존 링크가 해제됩니다.":
            status?"현재 사용 중인 초대 링크가 없습니다.":""}</p>
          <small>새 링크는 공동편집을 종료하거나 링크를 해제할 때까지 유효합니다. 게스트도 참여할 수 있습니다.</small>
          <form onSubmit={e=>{e.preventDefault();void change(new FormData(e.currentTarget));}}>
            <label>입장 방식<select value={password?"protected":"open"} onChange={e=>protect(e.target.value==="protected")}>
              <option value="open">암호 없이 참여</option><option value="protected">암호 입력 후 참여</option>
            </select></label>
            {password&&<label>입장 암호<input name="password" value={key} onChange={e=>typeKey(e.target.value)} type="password" autoComplete="new-password" required minLength={6} maxLength={64} placeholder="6자 이상"/></label>}
            <div className="organize-actions">
              {replacing&&<button type="button" disabled={busy} onClick={cancelReplacement}>취소</button>}
              <button className="primary" disabled={busy||!status||(password&&(key.length<6||key.trim()!==key))}>{status?.active?"링크 새로 만들기":"링크 만들기"}</button>
            </div>
          </form></>}
        {status===null&&<p role="alert">링크 상태를 확인하지 못했습니다. 창을 다시 열어 확인하세요.</p>}
        {status?.active&&<>
          <p>링크를 새로 만들거나 해제하면 게스트 연결이 종료됩니다. 이미 참여한 회원은 계속 편집할 수 있습니다.</p>
          <button className="danger" disabled={busy} onClick={()=>{if(confirm("초대 링크를 해제하고 참여 중인 게스트의 연결을 종료할까요?"))void change();}}>링크 해제</button>
        </>}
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

type Entry={origin:string;sessionId:string;sessionProof:string;timing:LiveTiming;collection?:CollectionInfo};
import {GuestForm} from "./FormIntake";
export function GuestPage({code,open,fill}:{code:string;fill:(account:string,auth:import("../scripts/form_lab/member").Invitation)=>void;open:(target:JoinedDocument)=>void}){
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
      setAccount(v.account);allowFill(!!v.form);setUploadOnly(!!v.uploadOnly);only(!!v.uploadOnly||!!v.replaced);setCollection(!!v.collection);requirePassword(v.password);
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
    {needsPassword!==undefined&&<form onSubmit={e=>{e.preventDefault();if(!direct)void join(new FormData(e.currentTarget));}}>
      {!account&&!direct&&<label>이름<input name="name" autoFocus required={!canFill} maxLength={10} placeholder="참여자에게 표시할 이름"/></label>}
      {needsPassword&&<label>입장 암호<input autoFocus={!!account} name="password" autoComplete="off" required maxLength={64} type="password"/></label>}
      <p>{uploadOnly?"배포 서식을 내려받아 PC에서 작성한 뒤 HWPX를 제출하세요.":direct?"새 배포판을 확인한 뒤 작성하세요.":collection?(account?"로그인한 계정으로 함께 작성하고 제출할 수 있습니다.":
        "로그인 없이 함께 작성하고 제출할 수 있습니다. 이름과 편집 내용은 다른 참여자에게 보입니다."):
        account?"로그인한 계정으로 참여합니다. 작업이 끝날 때까지 ‘공동편집’에서 이 문서를 다시 열 수 있습니다.":
        "로그인 없이 참여합니다. 이름과 편집 내용은 다른 참여자에게 보이며, 회원이 버전을 저장합니다."}</p>
      {!direct&&<button className="primary" disabled={busy}>{busy?"입장 중…":"참여하기"}</button>}
      {canFill&&<div className="guest-form-entry"><button type="button" className="secondary" disabled={busy} onClick={e=>{
        const form=e.currentTarget.form!;
        if(!form.reportValidity())return;
        const auth={doc,token,password:String(new FormData(form).get("password")??"")};
        if(account)fill(account,auth);else submitForm(auth);
      }}>{uploadOnly?"PC 한/글 파일 제출":"서식 채우기로 작성"}</button>
        {!uploadOnly&&<small>빈 서식에서 개인 초안을 시작합니다. 공동편집 중인 내용은 가져오지 않으며 제출한 사본만 담당자에게 전달됩니다.</small>}</div>}
    </form>}
    {note?<p role="alert">{note}</p>:needsPassword===undefined&&<p>링크 확인 중…</p>}
  </div></main>;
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
  const [hint,setHint]=useState("");
  useEditorFocus(frame,entry.origin,note==="동기화됨");
  useHostSave(frame,entry.origin,entry.sessionId,
    ()=>setHint(entry.collection?"작성 내용은 자동 동기화됩니다. 제출하려면 상단의 제출 버튼을 누르세요.":"게스트는 버전을 저장할 수 없습니다. 참여 회원에게 저장을 요청하세요."),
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
          const result=await OneditHostClient.connect(el,entry.origin,{
            sessionId:entry.sessionId, sessionProof:entry.sessionProof, permissions:["read","edit"],
            ...(entry.collection?{liveSync:true}:{})
          });
          client=result.client;
          if(!active)return client.close();
          timing.start("syncMs");
          const session=entry.collection&&{
            collection:entry.collection,client,sessionId:entry.sessionId,url:"/work/guest/submission"
          };
          const update=(state:State)=>{
            if(!active)return;
            const status=state.live?.status;
            const ended=status==="revoked"||status==="ended"||status==="restored";
            if(status==="online")timing.start("displayMs");
            else if(ended||status==="error")timing.finish("error");
            setOnline(status==="online");
            const issue=session&&syncIssue(state);
            if(session){
              bind(ended?undefined:session);
              setSynced(!issue);
            }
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
    return ()=>{active=false;stop();client?.close();};
  },[entry,attempt,failed]);
  if(failed)return <main className="guest-page"><div className="organize coauthor">
    <h2>{entry.collection?"문서 취합":"공동편집"}</h2><p role="status">{note}</p>
    <button className="primary" onClick={retry}>다시 참여</button>
  </div></main>;
  return <main className="guest-editor"><header className="editor-status">게스트 · 공동편집 <span role="status">{note==="동기화됨"&&hint?hint:note}</span></header>
    {submission&&<SubmissionBar session={submission} disabled={!synced}/>}
    <LiveEditorFrame key={attempt} frame={frame} retry={!!attempt} origin={entry.origin} sandbox={editorSandbox(false,true)}/>
  </main>;
}
