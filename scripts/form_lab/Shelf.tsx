import {api,host,collect,fromPacket,type Link,type Invitation} from "./member";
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
  return <button className="primary" disabled={!!state} onClick={save}>{state||"내 서식에 저장"}</button>;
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
        <p><label><input type="checkbox" checked={ok} onChange={e=>confirm(e.target.checked)}/> {data.images.length?"그림 속 정보까지 확인했고":"남는 문구를 확인했고"} 이 내용을 공유해도 됩니다.</label></p>
        <p>저장한 서식은 내 서식에서 동료에게 공유할 수 있습니다. 이미 전달한 사본은 회수할 수 없습니다.</p>
        {ok&&<div className="actions"><SaveButton item={item}/><button className="secondary" onClick={()=>collect(item.file)}>자료 취합 요청</button><Share item={item}/>
          <button className="secondary" onClick={()=>write(asFile(item))}>이 서식으로 작성 →</button></div>}
      </>}
    </dialog></>;
}
export function Shelf({open,busy,demo,restore,receive}:{restore:(file:string)=>void;receive:(file:File,link:Link,label:string)=>void;open:(file:File,refs?:File[])=>void;busy:boolean;demo:()=>void}){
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
  const reload=()=>api("").then(set).catch(()=>fail("서식 목록을 열 수 없습니다."));
  useEffect(()=>{void reload();},[]);
  async function select(row:ItemRow,action=""){
    fail("");
    try{
      const path="/item/"+row.id;
      if(!action){
        const {file}=await api(path);
        if(row.kind==="draft")restore(file);
        else open(asFile({file,name:row.name}));
        return;
      }
      const email=action==="share"?prompt("이 판본을 받을 동료의 갈피 이메일 주소"):"";
      if(action==="share"?!email:!confirm(action==="delete"?"이 판본과 공유를 삭제할까요?":"이 판본의 모든 공유를 해제할까요?"))return;
      await api(path,{action,email});await reload();
    }catch(e){fail((e as Error).message);}
  }
  const [receiving,setReceiving]=useState(false);
  useEffect(()=>{
    const auth=host.invitation;
    if(auth){delete host.invitation;void accept(auth);}
  },[]);
  async function accept(auth?:Invitation){
    if(receiving||busy)return;
    setReceiving(true);fail("");
    try{
      if(!auth){
        const u=new URL(url),match=/^#join=(T[a-f0-9]{16})\.([a-f0-9]{64})$/.exec(u.hash);
        if(u.origin!==location.origin||!match)throw Error();
        auth={doc:match[1],token:match[2],password};
      }
      const data=await api("/receive",auth);
      receive(fromPacket(data),{...auth,version:data.version},data.title+" · "+data.name+(data.previous?" · 수정 제출":""));
    }catch{fail("취합 작성 링크와 암호, 제출 권한을 확인하세요. 주간업무보고는 전용 메뉴에서 작성하세요.");}
    finally{setReceiving(false);}
  }
  return <section className="intro shelf"><h1>받은 서식에 답변하기</h1>
    {receiving&&<p role="status">취합 권한과 원본 서식을 확인하고 있습니다.</p>}
    <p>한글 파일과 근거자료를 함께 넣으세요. 칸을 지정하지 않아도 서식에 맞춰 초안을 작성합니다.</p>
    <label className={"drop-form"+(over?" dragging":"")}
      onDragOver={e=>{e.preventDefault();drag(true);}} onDragLeave={()=>drag(false)}
      onDrop={e=>{e.preventDefault();drag(false);attach(Array.from(e.dataTransfer.files));}}>
      <span className="inbox-icon" aria-hidden="true">↑</span>
      <strong>{busy?"이 PC에서 서식 분석 중…":"받은 서식과 자료를 끌어 놓거나 선택하세요"}</strong>
      <small>작성할 서식　HWP · HWPX · .galpi　　참고자료　HWPX · TXT · MD · CSV</small>
      <input multiple type="file" aria-label="받은 서식 열기" accept=".hwp,.hwpx,.galpi,.txt,.md,.csv" disabled={busy}
        onChange={e=>{attach(Array.from(e.target.files??[]));e.target.value="";}}/></label>
    {!!pending.length&&<div className="pick-target"><b>어느 파일에 답변을 작성할까요?</b>
      <p>선택하지 않은 문서는 참고자료로 열립니다. AI에 보낼 글자는 다음 화면에서 확인하세요.</p>
      {pending.filter(f=>/\.(galpi|hwpx?)$/i.test(f.name)).map((f,i)=><button key={i} className="secondary" disabled={busy}
        onClick={()=>{ask([]);open(f,pending.filter(x=>x!==f&&!/\.galpi$/i.test(x.name)));}}>{f.name}</button>)}</div>}
    <div className="bar receive-note"><small>파일 분석은 이 PC에서 처리합니다. AI 작성 시에는 확인한 글자만 보냅니다.</small>
      <button disabled={busy} className="secondary" onClick={demo}>사업 계획 예시로 체험 →</button></div>
    <details><summary>취합 작성 링크로 열기</summary>
      <div className="actions"><input aria-label="취합 작성 링크" placeholder="받은 작성 링크" autoComplete="off" value={url} onChange={e=>link(e.target.value)}/>
      <input aria-label="작성 링크 암호" type="password" autoComplete="off" placeholder="암호가 있는 경우" value={password} onChange={e=>secret(e.target.value)}/>
      <button className="secondary" disabled={!url||busy||receiving} onClick={()=>void accept()}>작성 링크 열기</button></div></details>
    {error&&<p className="warn" role="alert">{error}</p>}
    {["작성 중인 문서","내 서식","공유받은 서식"].map((heading,i)=>{
      const rows=list.filter(r=>i===0?r.kind==="draft":r.kind==="form"&&r.mine===(i===1));
      return <section key={heading}><h2>{heading} <small>{rows.length}</small></h2>
      {rows.map(row=><div className="bar" key={row.id}><b>{row.name} · v{row.version}</b><div className="actions">
        {row.mine&&row.kind==="form"&&<button className="secondary" disabled={busy} onClick={()=>select(row,"share")}>공유</button>}
        {row.mine&&row.shared&&<button className="secondary" disabled={busy} onClick={()=>select(row,"revoke")}>공유 해제</button>}
        {row.mine&&<button className="secondary" disabled={busy} onClick={()=>select(row,"delete")}>삭제</button>}
        <button className="primary" disabled={busy} onClick={()=>select(row)}>{i?"작성하기 →":"이어서 작성"}</button>
      </div></div>)}</section>;
    })}
    <small>저장할 때마다 새 판본으로 보관합니다. 공유한 판본에는 이후 수정 내용이 반영되지 않습니다.</small>
  </section>;
}
