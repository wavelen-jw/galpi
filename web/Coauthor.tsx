import {InviteCopy} from "./InviteCopy";
import {createPortal} from "react-dom";
import {useEffect,useLayoutEffect,useRef,useState} from "react";
import {OneditHostClient} from "onedit-live-sdk";
import {Icon,Modal} from "./ui";
import {request,type TeamClient,type PanelTarget} from "./Teams";
import "./coauthor.css";

type Target={team:string;doc:string};
type Created=Target & {url:string;protected:boolean;expires:number};
function GuestInvitation({name,url,expires,protectedLink}:{name:string;url:string;expires:number;protectedLink:boolean}){
  const until=new Date(expires*1000).toLocaleString("ko-KR",{timeZone:"Asia/Seoul",month:"long",day:"numeric",hour:"2-digit",minute:"2-digit"})+" (한국시간)";
  return <>
    <strong>{name}</strong>
    <p>로그인 없이 여러 명이 함께 편집합니다. {protectedLink?"암호는 따로 전달하세요.":"링크를 받은 누구나 참여합니다."}</p>
    <small>입장 기한 · {until}</small>
    <InviteCopy key={url} label="공동작성 초대 링크" url={url}/>
  </>;
}
// Keep the invitation in memory only, separate from editor requests and drafts.
const invitations=new WeakMap<PanelTarget,Created>();
const guestUrl=(result:{doc:string;token:string})=>location.origin+"/#join="+result.doc+"."+result.token;
type Recent=Target & {name:string;number:number;space:string};

export function Coauthor({client,close,refresh}:{client:TeamClient;close:()=>void;refresh:()=>void}){
  const [upload,choose]=useState(true);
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
  function switchSource(next:boolean){
    if(upload===next)return;
    choose(next);setFile(undefined);highlight(false);rename("");fail("");
  }
  const [title,rename]=useState("");

  const [rows,list]=useState<Recent[]>([]);
  const [error,fail]=useState("");
  const [busy,lock]=useState(false);
  const [created,remember]=useState<Created>();
  const [protectedLink,protect]=useState(false);
  useEffect(()=>{
    let active=true;
    request(client,"/coauthor").then(items=>{if(active)list(items);})
      .catch(()=>{if(active)fail("최근 문서를 불러오지 못했습니다.");});
    return ()=>{active=false;};
  },[client]);
  async function enter(target?:Target,fields?:FormData){
    if(busy||!client.openPanel)return;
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
        const made={team:saved.team,doc:saved.doc,url:guestUrl(saved),protected:protectedLink,expires:saved.expires};
        remember(made);refresh();return;
      }
      if(!target)return;
      const {team,doc:docId}=target;
      const current=await request(client,"/"+team+"?focus="+docId);
      const doc=current.docs.find((d:PanelTarget["doc"])=>d.id===docId);
      if(!doc||!current.live||!current.panel||!["owner","edit"].includes(current.role))
        throw Error("공동작성 권한과 문서 상태를 확인해 주세요.");
      const panel:PanelTarget={...current.panel,team,doc,allowPrint:true,owner:current.role==="owner"};
      if("url" in target)invitations.set(panel,target as Created);
      await client.openPanel(panel);
      close();
    }catch(e){fail((e as Error).message);}
    finally{lock(false);}
  }
  return <Modal title="함께 쓰기" variant="organize coauthor" close={()=>{if(!busy)close();}}>
    <div className="panel-body">
      {created?<div className="invite-ready">
        <h3>초대 링크를 만들었습니다</h3>
        <GuestInvitation name={title.trim().replace(/\.hwpx$/i,"")+".hwpx"} url={created.url}
          expires={created.expires} protectedLink={created.protected}/>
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
              <rect x="159" y="20" width="24" height="16" rx="8" stroke="#9986ef"/>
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
        {protectedLink&&<label>입장 암호<input type="password" name="password" required minLength={6} maxLength={64} autoComplete="new-password" placeholder="6자 이상 · 링크와 별도로 전달하세요"/></label>}
        </fieldset>
        <p>{protectedLink?"링크와 암호를 받은 사람은":"링크를 받은 사람은 누구나"} 24시간 동안 로그인 없이 함께 편집할 수 있습니다.</p>
        <div className="organize-actions"><button className="primary" disabled={busy||(upload&&!file)}>{busy?"준비 중…":"초대 링크 만들기"}</button></div>
      </form>}
      {error&&<p role="alert">{error}</p>}
      {!!rows.length&&!created&&<section><b>최근 공동 문서</b>{rows.map(t=>
        <button key={t.doc} className="move-to" disabled={busy} onClick={()=>void enter(t)}>
          <Icon name="editor" size={17}/><span>{t.name}<small>{t.space!==t.name?t.space+" · ":""}v{t.number}</small></span>
        </button>)}</section>}
    </div>
  </Modal>;
}

export function GuestLink({client,target}:{client:TeamClient;target:PanelTarget}){
  const [shown,show]=useState(false);
  const [password,protect]=useState(invitations.get(target)?.protected??false);
  const [url,setUrl]=useState(invitations.get(target)?.url??"");
  const [expires,setExpires]=useState(invitations.get(target)?.expires??0);
  useEffect(()=>{
    if(!url)return;
    const timer=window.setTimeout(()=>{setUrl("");invitations.delete(target);say("링크가 만료되었습니다. 새로 만들어 주세요.");},Math.max(0,expires*1000-Date.now()));
    return ()=>clearTimeout(timer);
  },[url,expires,target]);
  const [busy,lock]=useState(false);
  const [note,say]=useState("");
  const path="/"+target.team+"/docs/"+target.doc.id+"/guest-link";
  async function change(fields?:FormData){
    lock(true);say("");
    try{
      if(!fields){
        await request(client,path,"DELETE");invitations.delete(target);setUrl("");say("링크를 해제했습니다.");return;
      }
      const result=await request(client,path,"POST",{password:password?fields.get("password"):undefined});
      const url=guestUrl(result);
      invitations.set(target,{team:target.team,doc:target.doc.id,url,protected:password,expires:result.expires});
      setExpires(result.expires);setUrl(url);
    }catch(e){say((e as Error).message);}
    finally{lock(false);}
  }
  return <>
    <button className="icon-btn" aria-label="공동작성 링크" title="공동작성 링크" onClick={()=>show(true)}><Icon name="people" size={17}/></button>
    {shown&&createPortal(<Modal title="공동작성 링크" variant="organize coauthor" close={()=>{if(!busy){show(false);say("");}}}>
      <div className="panel-body">
        {url?<GuestInvitation name={target.doc.name} url={url} expires={expires} protectedLink={password}/>:<>
          <b>{target.doc.name}</b>
          <p>여러 명이 24시간 동안 로그인 없이 이 문서를 편집할 수 있습니다.</p>
          <form onSubmit={e=>{e.preventDefault();void change(new FormData(e.currentTarget));}}>
            <label>입장 방식<select value={password?"protected":"open"} onChange={e=>protect(e.target.value==="protected")}>
              <option value="open">이름만 입력</option><option value="protected">이름과 암호 입력</option>
            </select></label>
            {password&&<label>입장 암호<input name="password" type="password" autoComplete="new-password" required minLength={6} maxLength={64} placeholder="6자 이상"/></label>}
            <div className="organize-actions"><button className="primary" disabled={busy}>링크 만들기</button></div>
          </form></>}
        <p>링크를 새로 만들거나 해제하면 기존 게스트의 연결이 종료됩니다.</p>
        <button className="danger" disabled={busy} onClick={()=>{if(confirm("초대 링크를 해제하고 참여 중인 게스트의 연결을 종료할까요?"))void change();}}>링크 해제</button>
        {note&&<p role="status">{note}</p>}
      </div>
    </Modal>,document.body)}
  </>;
}

type Entry={origin:string;sessionId:string;sessionProof:string};
export function GuestPage({code}:{code:string}){
  const [needsPassword,requirePassword]=useState<boolean>();
  const [entry,admit]=useState<Entry>();
  const [busy,lock]=useState(false);
  const [note,say]=useState("");
  const [doc,token]=code.split(".");
  useEffect(()=>{
    let active=true;
    lookup({doc,token}).then(v=>{if(active)requirePassword(v.password);}).catch(e=>{if(active)say(e.message);});
    return ()=>{active=false;};
  },[doc,token]);
  async function join(fields:FormData){
    lock(true);say("");
    try{admit(await lookup({doc,token,name:String(fields.get("name")).trim(),password:fields.get("password")??""}));}
    catch(e){say((e as Error).message);}
    finally{lock(false);}
  }
  if(entry)return <GuestEditor entry={entry}/>;
  return <main className="guest-page"><div className="organize coauthor">
    <strong>모두의 행정AI</strong><h2>함께 쓰기</h2>
    {needsPassword!==undefined&&<form onSubmit={e=>{e.preventDefault();void join(new FormData(e.currentTarget));}}>
      <label>이름<input name="name" autoFocus required maxLength={10} placeholder="참여자에게 표시할 이름"/></label>
      {needsPassword&&<label>입장 암호<input name="password" autoComplete="off" required maxLength={64} type="password"/></label>}
      <p>로그인 없이 참여합니다. 이름과 편집 내용은 다른 참여자에게 보이며, 회원이 버전을 저장합니다.</p>
      <button className="primary" disabled={busy}>{busy?"입장 중…":"참여하기"}</button>
    </form>}
    {note?<p role="alert">{note}</p>:needsPassword===undefined&&<p>링크 확인 중…</p>}
  </div></main>;
}

async function lookup(data:object){
  const r=await fetch("/work/guest",{method:"POST",credentials:"omit",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
  if(!r.ok)throw Error(r.status===410?"만료되었거나 해제된 링크입니다.":r.status===403?"입장 암호를 확인해 주세요.":
    r.status===429?"잠시 후 다시 시도해 주세요.":r.status===422?"이름은 한글, 영문, 숫자, 공백 등 10자 이내로 입력하세요.":"공동 문서를 열 수 없습니다. 작성자에게 확인해 주세요.");
  return r.json();
}

function GuestEditor({entry}:{entry:Entry}){
  const frame=useRef<HTMLIFrameElement>(null);
  const [note,say]=useState("공동 문서를 여는 중…");
  useLayoutEffect(()=>{
    let client:OneditHostClient|undefined,active=true;
    const fail=()=>{if(active)say("연결할 수 없습니다. 초대 링크를 다시 열어 주세요.");};
    const timer=setTimeout(fail,45000);
    async function ready(e:MessageEvent){
      if(!frame.current||e.source!==frame.current.contentWindow||e.origin!==entry.origin||e.data?.type!=="galpi-ready")return;
      window.removeEventListener("message",ready);
      try{
        const result=await OneditHostClient.connect(frame.current,entry.origin,{
          sessionId:entry.sessionId, sessionProof:entry.sessionProof, permissions:["read","edit"]
        });
        client=result.client;
        if(!active)return client.close();
        clearTimeout(timer);
        const update=(status?:string)=>say(status==="online"?"동기화됨":status==="revoked"||status==="ended"?"공동작성이 종료되었습니다.":"연결 확인 중…");
        client.subscribe(e=>{if(e.state)update(e.state.live?.status);});
        update((await client.request("getState",{})).live?.status);
      }catch{fail();}
    }
    window.addEventListener("message",ready);
    return ()=>{active=false;clearTimeout(timer);window.removeEventListener("message",ready);client?.close();};
  },[entry]);
  return <main className="guest-editor"><header className="editor-status">게스트 · 공동작성 <span role="status">{note}</span></header>
    <iframe ref={frame} title="온편집 공동편집" sandbox="allow-scripts allow-same-origin" src={entry.origin+"/ai/live/"} referrerPolicy="no-referrer"/>
  </main>;
}
