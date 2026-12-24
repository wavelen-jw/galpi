import {createPortal} from "react-dom";
import {useEffect,useLayoutEffect,useRef,useState} from "react";
import {OneditHostClient} from "onedit-live-sdk";
import {Icon,Modal} from "./ui";
import {request,type TeamClient,type PanelTarget} from "./Teams";
import "./coauthor.css";

type Target={team:string;doc:string};
type Created=Target & {url:string;protected:boolean};
// Keep the invitation in memory only, separate from editor requests and drafts.
const invitations=new WeakMap<PanelTarget,Created>();
const guestUrl=(result:{doc:string;token:string})=>location.origin+"/#join="+result.doc+"."+result.token;
type Recent=Target & {name:string;number:number;space:string};

export function Coauthor({client,close,refresh}:{client:TeamClient;close:()=>void;refresh:()=>void}){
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
        const saved=await request(client,"/coauthor","POST",{
          title:String(fields.get("title")).trim(),guest:protectedLink?{password:fields.get("password")}:{}
        });
        const made={team:saved.team,doc:saved.doc,url:guestUrl(saved),protected:protectedLink};
        remember(made);target=made;refresh();
        try{await navigator.clipboard.writeText(made.url);}
        catch{fail("자동 복사가 차단되었습니다. 아래 링크를 직접 복사해 주세요.");return;}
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
      {created?<><p>문서를 만들었습니다. 업무공간 → 공동작업에서 다시 열 수 있습니다.</p>
        <input aria-label="공동작성 초대 링크" readOnly value={created.url} onFocus={e=>e.target.select()}/>
        <button className="primary" disabled={busy} onClick={()=>void enter(created)}>문서 열기</button></>:
      <form onSubmit={e=>{e.preventDefault();void enter(undefined,new FormData(e.currentTarget));}}>
        <label>문서 제목<input name="title" data-initial-focus required maxLength={195} pattern=".*\S.*" placeholder="예시  1월 업무계획"/></label>
        <label className="with-password"><input type="checkbox" checked={protectedLink} onChange={e=>protect(e.target.checked)}/>입장 암호 설정</label>
        {protectedLink&&<label>입장 암호<input type="password" name="password" required minLength={6} maxLength={64} autoComplete="new-password" placeholder="6자 이상 · 링크와 별도로 전달하세요"/></label>}
        <p>{protectedLink?"링크와 암호를 받은 사람은":"링크를 받은 사람은 누구나"} 24시간 동안 로그인 없이 함께 편집할 수 있습니다.</p>
        <div className="organize-actions"><button className="primary" disabled={busy}>{busy?"준비 중…":"링크 복사하고 시작"}</button></div>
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
      setUrl(guestUrl(result));
    }catch(e){say((e as Error).message);}
    finally{lock(false);}
  }
  return <>
    <button className="icon-btn" aria-label="공동작성 링크" title="공동작성 링크" onClick={()=>show(true)}><Icon name="people" size={17}/></button>
    {shown&&createPortal(<Modal title="공동작성 링크" variant="organize coauthor" close={()=>{if(!busy){show(false);say("");}}}>
      <div className="panel-body">
        <b>{target.doc.name}</b>
        <p>24시간 동안 여러 명이 로그인 없이 이름을 입력해 이 문서를 함께 편집합니다. 링크를 전달받은 누구나 참여할 수 있습니다.</p>
        {url?<><input aria-label="공동작성 초대 링크" readOnly value={url} onFocus={e=>e.target.select()}/>
          <p>{password?"암호는 링크와 따로 알려 주세요.":"암호 없이 입장합니다."}</p>
          <div className="organize-actions"><button className="primary" onClick={async()=>{
            try{await navigator.clipboard.writeText(url);say("링크를 복사했습니다.");}catch{say("링크를 선택해 복사하세요.");}
          }}>링크 복사</button></div></>:
          <form onSubmit={e=>{e.preventDefault();void change(new FormData(e.currentTarget));}}>
            <label>입장 방식<select value={password?"protected":"open"} onChange={e=>protect(e.target.value==="protected")}>
              <option value="open">이름만 입력</option><option value="protected">이름과 암호 입력</option>
            </select></label>
            {password&&<label>입장 암호<input name="password" type="password" autoComplete="new-password" required minLength={6} maxLength={64} placeholder="6자 이상"/></label>}
            <div className="organize-actions"><button className="primary" disabled={busy}>링크 만들기</button></div>
          </form>}
        <p>링크를 새로 만들거나 해제하면 기존 게스트의 연결이 종료됩니다.</p>
        <button className="danger" disabled={busy} onClick={()=>void change()}>링크 해제</button>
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
      <p>이름은 다른 참여자에게 보입니다. 게스트의 편집은 실시간으로 공유되며 정식 버전 저장은 회원이 합니다.</p>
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
  return <main className="guest-editor"><header>게스트 · 공동작성 <span role="status">{note}</span></header>
    <iframe ref={frame} title="온편집 공동편집" sandbox="allow-scripts allow-same-origin" src={entry.origin+"/ai/live/"} referrerPolicy="no-referrer"/>
  </main>;
}
