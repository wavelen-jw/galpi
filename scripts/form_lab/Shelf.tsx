import {Delivery} from "./Delivery";
import {decide} from "./decide";
import {api,host,collect,type Link} from "./member";
import {useEffect,useRef,useState} from "react";
import {explain} from "../../web/onedit";

export type Review={file:string;fixed:string;images:string[];settings:Record<string,string>[];fields:string[]};
type Item={name:string;when:number;file:string};

export function asFile(item:Pick<Item,"name"|"file">){
  return new File([item.file],item.name.replace(/[^\p{L}\p{N} _-]/gu,"_")+".galpi",{type:"application/json"});
}
export function Share({item}:{item:Pick<Item,"name"|"file">}){
  return <button className="secondary" onClick={()=>{
    const file=asFile(item),link=document.createElement("a");
    link.href=URL.createObjectURL(file);link.download=file.name;link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),30000);
  }}>공유 파일 내려받기</button>;
}
export function SaveButton({item,done}:{item:Pick<Item,"name"|"file">;done?:()=>void}){
  const [state,set]=useState("");
  async function save(){
    set("저장 중…");
    try{
      const r=await api("/save",{...item,kind:"form"});
      set("저장됨 · v"+r.version);done?.();
    }catch(e){set("");window.alert((e as Error).message);}
  }
  return <><LocalSave item={item}/>{!host.trial&&<button className="primary" disabled={!!state} onClick={save}>{state||"내 계정에 저장"}</button>}</>;
}
export function Publish({review,write}:{review:(name:string)=>Promise<Review>;write:(file:File)=>void}){
  const dialog=useRef<HTMLDialogElement>(null);
  const [name,title]=useState(""),[data,show]=useState<Review>(),[ok,confirm]=useState(false);
  const [error,fail]=useState(""),[busy,wait]=useState(false);
  async function check(){
    wait(true);fail("");confirm(false);show(undefined);
    try{show(await review(name.trim()));}
    catch(e){
      fail(e instanceof Error&&e.message==="editor_shared_form_private"?
        "남길 문구에 연락처 등이 있습니다. 해당 위치를 비우거나 입력칸으로 지정하세요.":explain(e));
    }finally{wait(false);}
  }
  const item={name:name.trim(),file:data?.file??""};
  return <><button disabled={busy} className="primary" onClick={()=>{show(undefined);fail("");confirm(false);dialog.current?.showModal();}}>서식 저장·공유</button>
    <dialog className="publish-form" ref={dialog}>
      <div className="bar"><h2>서식 저장·공유</h2><button className="secondary" onClick={()=>dialog.current?.close()}>닫기</button></div>
      <p>입력칸과 ‘비우기’의 원문, 시험 원고는 제외합니다. 이름에 개인정보를 넣지 마세요.</p>
      <div className="actions"><input autoComplete="off" type="text" value={name} aria-label="서식 이름" placeholder="서식 이름" maxLength={70} disabled={busy}
        onChange={e=>{title(e.target.value);show(undefined);confirm(false);}}/>
        <button className="secondary" disabled={!name.trim()||busy} onClick={check}>{busy?"확인 중…":"공유 내용 확인"}</button></div>
      {error&&<p role="alert" className="warn">{error}</p>}
      {data&&<>
        <h3>이용자가 채울 칸</h3><p>{data.fields.filter(f=>f!=="비우기").join(" · ")}</p>
        <h3>그대로 남는 문구와 그림 {data.images.length}개</h3>
        <div className="fixed-copy">{[data.fixed,...data.settings.map(s=>Object.values(s).flat().join(" "))].filter(Boolean).join("\n")||"고정 문구 없음"}
          {data.images.map((src,i)=><img key={i} src={src} alt={"유지할 그림 "+(i+1)}/>)}</div>
        <p><label className="share-consent"><input type="checkbox" checked={ok} onChange={e=>confirm(e.target.checked)}/> {data.images.length?"그림 속 정보까지 확인했고":"남는 문구를 확인했고"} 이 내용을 공유해도 됩니다.</label></p>
        <p>저장한 서식은 내 서식에서 동료에게 공유할 수 있습니다. 이미 전달한 사본은 회수할 수 없습니다.</p>
        {ok&&<p className="distribution-tip"><b>여러 기관의 답변을 받으려면</b> ‘문서 취합 요청’에서 대상과 기한을 정하고 취합을 시작한 뒤 작성 링크를 전달하세요.</p>}
        {ok&&<div className="actions"><SaveButton item={item}/><button className="secondary" onClick={()=>collect(item.file)}>문서 취합 요청</button><Share item={item}/>
          <button className="secondary" onClick={()=>write(asFile(item))}>이 서식으로 작성 →</button></div>}
      </>}
    </dialog></>;
}
export function Shelf({open,busy,demo,restore,receive,manage=false}:{manage?:boolean;restore:(file:string)=>void;receive:(file:File,link:Link,label:string)=>void;open:(file:File,refs?:File[])=>void;busy:boolean;demo:()=>void}){
  const [pending,ask]=useState<File[]>([]);
  const [over,drag]=useState(false);
  function attach(files:File[]){
    if(!files.length||busy)return;
    fail("");ask([]);
    const targets=files.filter(f=>/\.(galpi|hwpx?)$/i.test(f.name));
    if(!targets.length){fail("작성할 일반 HWP·HWPX 또는 .galpi 서식을 포함해 주세요.");return;}
    if(targets.length>1){ask(files);return;}
    open(targets[0],files.filter(f=>f!==targets[0]));
  }
  type ItemRow={id:string;name:string;version:number;mine:boolean;kind:string;shared:boolean};
  const [list,set]=useState<ItemRow[]>([]),[error,fail]=useState("");
  const [url,link]=useState(""),[password,secret]=useState("");
  const [loading,load]=useState(true),[picking,pick]=useState(false);
  const reload=()=>api("").then(set).catch(()=>fail("서식 목록을 열 수 없습니다.")).finally(()=>load(false));
  useEffect(()=>{if(!host.trial&&!host.invitation)void reload();},[]);
  async function select(row:ItemRow,action=""){
    fail("");pick(true);
    try{
      const path="/item/"+row.id;
      if(!action||action==="collect"){
        const {file}=await api(path);
        if(action==="collect")collect(file);
        else if(row.kind==="draft")restore(file);
        else open(asFile({file,name:row.name}));
        return;
      }
      const email=action==="share"?prompt("이 판본을 받을 동료가 온AI에 가입한 이메일 주소"):"";
      if(action==="share"?!email:!confirm(action==="delete"?"이 판본과 공유를 삭제할까요?":"이 판본의 모든 공유를 해제할까요?"))return;
      await api(path,{action,email});await reload();
    }catch(e){fail((e as Error).message);}
    finally{pick(false);}
  }
  const [receiving,setReceiving]=useState(false);

  const [linkError,setLinkError]=useState("");
  async function accept(){
    if(receiving||busy)return;
    const value=url.trim();
    const parsed=URL.canParse(value)?new URL(value):undefined;
    if(parsed&&parsed.origin!==location.origin){
      setLinkError("다른 사이트에서 발급한 링크입니다. 이 사이트에서 받은 취합 작성 링크를 입력하세요.");
      return;
    }
    const match=parsed&&/^#join=(T[a-f0-9]{16})\.([a-f0-9]{64})$/.exec(parsed.hash);
    if(!match||value!==location.origin+"/"+match[0]){
      setLinkError("취합 작성 링크 형식이 올바르지 않습니다. 담당자에게 받은 주소 전체를 붙여 넣으세요.");
      return;
    }
    const auth={doc:match[1],token:match[2],password};
    setReceiving(true);setLinkError("");fail("");
    try{
      await api("/receive",auth);
      host.invitation=auth;
    }catch{setLinkError("작성 링크를 열지 못했습니다. 링크 유효기간, 암호와 제출 권한을 확인하세요. 주간업무보고는 전용 메뉴에서 작성하세요.");}
    finally{setReceiving(false);}
  }
  if(host.invitation)return <Delivery auth={host.invitation} receive={receive}/>;
  if(host.picker)return <section className="intro shelf template-picker">
    <p>취합에 사용할 빈 서식을 선택하세요. 선택한 판본을 요청서에 연결합니다.</p>
    {error&&<p role="alert" className="warn">{error}</p>}
    {loading?<p role="status">저장한 서식을 불러오는 중…</p>:[true,false].map(mine=>{
      const rows=list.filter(r=>r.kind==="form"&&r.mine===mine);
      return <section className="library" key={String(mine)}>
        <h2>{mine?"내 서식":"공유받은 서식"} <small>{rows.length}개</small></h2>
        {rows.map(row=><div key={row.id} className="bar"><b>{row.name} · v{row.version}</b>
          <button className="secondary" disabled={picking} onClick={()=>select(row,"collect")}>서식 선택</button></div>)}
        {!rows.length&&<small>{mine?"계정에 저장한 빈 서식이 없습니다.":"공유받은 빈 서식이 없습니다."}</small>}
      </section>;
    })}
    <Library open={open} busy={picking} picker/>
    <button className="secondary" onClick={host.close}>요청 작성으로 돌아가기</button>
  </section>;
  return <section className="intro shelf">{!manage&&<><h1>받은 서식에 답변하기</h1>
    {receiving&&<p role="status">취합 권한과 원본 서식을 확인하고 있습니다.</p>}
    <p>한글 파일과 근거자료를 함께 넣으세요. 칸을 지정하지 않아도 서식에 맞춰 초안을 작성합니다.</p>
    {!host.trial&&<details className="invitation-choice"><summary>취합 작성 링크로 열기</summary>
      <p>담당자에게 받은 링크로 열면 작성 후 바로 제출할 수 있습니다.</p>
      <form className="actions" onSubmit={e=>{e.preventDefault();void accept();}}>
      <input aria-label="취합 작성 링크" aria-invalid={!!linkError} aria-describedby={linkError?"link-error":undefined} disabled={receiving} placeholder="받은 작성 링크" autoComplete="off" value={url} onChange={e=>{link(e.target.value);setLinkError("");}}/>
      <input aria-label="작성 링크 암호" type="password" autoComplete="off" placeholder="암호가 있는 경우" value={password} disabled={receiving} aria-describedby={linkError?"link-error":undefined} onChange={e=>{secret(e.target.value);setLinkError("");}}/>
      <button className="secondary" type="submit" disabled={!url.trim()||busy||receiving}>작성 링크 열기</button></form>
      {linkError&&<p id="link-error" role="alert">{linkError}</p>}</details>}
    <label className={"drop-form"+(over?" dragging":"")}
      onDragOver={e=>{e.preventDefault();drag(true);}} onDragLeave={()=>drag(false)}
      onDrop={e=>{e.preventDefault();drag(false);attach(Array.from(e.dataTransfer.files));}}>
      <span className="inbox-icon" aria-hidden="true">↑</span>
      <strong>{busy?"이 PC에서 서식 분석 중…":"받은 서식과 자료를 끌어 놓거나 선택하세요"}</strong>
      <small>작성할 서식&#12288;HWP · HWPX · .galpi&#12288;&#12288;참고자료&#12288;HWPX · TXT · MD · CSV</small>
      <input multiple type="file" aria-label="받은 서식 열기" accept=".hwp,.hwpx,.galpi,.txt,.md,.csv" disabled={busy}
        onChange={e=>{attach(Array.from(e.target.files??[]));e.target.value="";}}/></label>
    {!!pending.length&&<div className="pick-target"><b>어느 파일에 답변을 작성할까요?</b>
      <p>선택하지 않은 문서는 참고자료로 열립니다. AI에 보낼 글자는 다음 화면에서 확인하세요.</p>
      {pending.filter(f=>/\.(galpi|hwpx?)$/i.test(f.name)).map((f,i)=><button key={i} className="secondary" disabled={busy}
        onClick={()=>{ask([]);open(f,pending.filter(x=>x!==f&&!/\.galpi$/i.test(x.name)));}}>{f.name}</button>)}</div>}
    <div className="bar receive-note"><small>파일 분석은 이 PC에서 처리합니다. AI 작성 시에는 확인한 글자만 보냅니다.</small>
      <button disabled={busy} className="secondary" onClick={demo}>사업 계획 예시로 체험 →</button></div>
    </>}
    {error&&<p className="warn" role="alert">{error}</p>}
    <Library open={open} manage={manage} busy={busy}/>{!host.trial&&["작성 중인 문서","내 서식","공유받은 서식"].map((heading,i)=>{
      const rows=list.filter(r=>i===0?r.kind==="draft":r.kind==="form"&&r.mine===(i===1));
      return <section key={heading}><h2>{heading} <small>{rows.length}</small></h2>
      {rows.map(row=><div className="bar" key={row.id}><b>{row.name} · v{row.version}</b><div className="actions">
        {i>0&&<button className="secondary" disabled={busy} onClick={()=>select(row,"collect")}>문서 취합 요청</button>}
        {row.mine&&row.kind==="form"&&<button className="secondary" disabled={busy} onClick={()=>select(row,"share")}>공유</button>}
        {row.mine&&row.shared&&<button className="secondary" disabled={busy} onClick={()=>select(row,"revoke")}>공유 해제</button>}
        {row.mine&&<button className="secondary" disabled={busy} onClick={()=>select(row,"delete")}>삭제</button>}
        <button className="primary" disabled={busy} onClick={()=>select(row)}>{i?"작성하기 →":"이어서 작성"}</button>
      </div></div>)}</section>;
    })}
    <small>저장할 때마다 새 판본으로 보관합니다. 공유한 판본에는 이후 수정 내용이 반영되지 않습니다.</small>
  </section>;
}
async function shelf<T>(write:boolean,run:(table:IDBObjectStore)=>IDBRequest<T>){
  // Legacy unscoped records have no provable owner. Leave them untouched.
  const scope=host.trial?"trial":host.guest?"guest":host.account?"member:"+host.account:"";
  if(!scope)throw Error("missing_form_owner");
  const digest=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(scope));
  const owner=Array.from(new Uint8Array(digest),b=>b.toString(16).padStart(2,"0")).join("");
  const db=await new Promise<IDBDatabase>((resolve,reject)=>{
    const req=indexedDB.open("galpi-form-lab-"+owner,1);
    req.onupgradeneeded=()=>req.result.createObjectStore("forms",{keyPath:"name"});
    req.onsuccess=()=>resolve(req.result);
    req.onerror=()=>reject(req.error);
  });
  try{
    return await new Promise<T>((resolve,reject)=>{
      const tx=db.transaction("forms",write?"readwrite":"readonly");
      const req=run(tx.objectStore("forms"));
      tx.oncomplete=()=>resolve(req.result);
      tx.onabort=()=>reject(tx.error);
    });
  }finally{db.close();}
}
const failure="이 브라우저에 저장할 수 없습니다. 저장 공간과 사이트 설정을 확인하세요.";
export function LocalSave({item,done}:{item:Pick<Item,"name"|"file">;done?:()=>void}){
  const [state,set]=useState("");
  async function save(){
    set("저장 중…");
    try{
      const data={...item,when:Date.now()};
      try{await shelf(true,s=>s.add(data));}
      catch(err){
        if(!(err instanceof DOMException&&err.name==="ConstraintError"))throw err;
        if(!await decide("같은 이름의 서식을 새 서식으로 바꿀까요?")){set("");return;}
        await shelf(true,s=>s.put(data));
      }
      set("저장됨");window.dispatchEvent(new Event("lab-shelf"));done?.();
    }catch{set("");set(failure);}
  }
  return <button className="primary" disabled={!!state} onClick={save}>{state||"이 PC에 저장"}</button>;
}
export function Library({open,busy,manage=false,picker=false,action="작성하기"}:{picker?:boolean;open:(file:File)=>void;busy:boolean;manage?:boolean;action?:string}){
  const [list,set]=useState<string[]>([]),[error,fail]=useState("");
  useEffect(()=>{
    const refresh=()=>{void shelf(false,s=>s.getAllKeys()).then(keys=>set(keys.map(String))).catch(()=>fail(failure));};
    refresh();window.addEventListener("lab-shelf",refresh);
    return ()=>window.removeEventListener("lab-shelf",refresh);
  },[]);
  async function select(name:string,remove=false){
    if(remove&&!await decide("이 브라우저에서 ‘"+name+"’ 서식을 삭제할까요?"))return;
    try{
      if(remove){await shelf(true,s=>s.delete(name));set(old=>old.filter(n=>n!==name));}
      else open(asFile(await shelf<Item>(false,s=>s.get(name))));
    }catch{fail("서식 목록이 변경됐거나 저장소를 열 수 없습니다. 새로고침해 주세요.");}
  }
  async function share(name:string){
    const item=await shelf<Item>(false,s=>s.get(name));
    const a=document.createElement("a");a.href=URL.createObjectURL(asFile(item));a.download=asFile(item).name;a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),30000);
  }
  return <section className="library">
    <h2>이 PC의 빈 서식 <small>{list.length}개 · 취합과 채우기 공용</small></h2>
    {list.map(name=><div className="bar" key={name}><b>{name}</b><div className="actions">
      <button className="secondary" disabled={busy} onClick={async()=>{
        try{
          const item=await shelf<Item>(false,s=>s.get(name));
          if(picker||await decide("이 PC의 빈 서식을 취합 요청에 사용할까요?","대상과 기한을 검토한 뒤 직접 시작하세요.","서식 선택"))collect(item.file);
        }catch{fail("서식 파일을 확인하세요.");}
      }}>{picker?"서식 선택":"문서 취합 요청"}</button>
      {manage&&<><button className="secondary" disabled={busy} onClick={()=>select(name,true)}>삭제</button>
        <button className="secondary" onClick={()=>share(name).catch(()=>fail(failure))}>공유 파일 받기</button></>}
      {!picker&&<button className="secondary" disabled={busy} onClick={()=>select(name)}>{action}</button>}</div></div>)}
    {!list.length&&<p>아직 저장된 서식이 없습니다. {picker?"요청 화면에서도 기기의 HWPX를 직접 선택할 수 있습니다.":manage?"아래에서 한글 파일(.hwpx)을 올려 첫 빈 서식을 만들어 보세요.":"위에서 받은 서식을 바로 열거나 서식 관리에서 새 빈 서식을 만드세요."}</p>}
    {error&&<p className="warn">{error}</p>}
    <small>{host.trial||host.guest?"같은 브라우저에서 다른 이용자도 열 수 있습니다.":"이 PC의 브라우저에서 현재 계정으로 다시 열 수 있습니다."} 공용 PC에서는 서식을 저장하지 마세요.</small>
  </section>;
}
