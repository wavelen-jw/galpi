import {useState,useEffect} from "react";
import {request,type TeamClient} from "./Teams";
import {Modal} from "./ui";
import {useMailbox} from "./WorksMail";
import type {Doc} from "./chatTypes";
import "./worksDesk.css";

export type WorksDraft={feature:string;target?:string;title?:string;body?:string;day?:string;start?:string;end?:string};
type Menu={features:Record<string,string>;boards:string[];channels:string[];executives:string[]};
type Row={level?:string;position?:string;telephone?:string;name?:string;unit?:string;email?:string;id?:string;title?:string;start?:string;end?:string;sender?:string;location?:string};
type Detail={sender?:string;title:string;body:string;files:{id:string;name:string;size:number}[]};
type Props={client:TeamClient;menu:Menu;draft:WorksDraft;docs:Doc[];close:()=>void;insert:(text:string)=>void;collections?:()=>void};

export function useWorksMenu(client?:TeamClient){
  const [state,set]=useState<{client:TeamClient;menu:Menu}>();
  useEffect(()=>{
    if(!client)return;
    let active=true;
    const load=()=>request(client,"/works").then((menu:Menu)=>{
      if(active)set(Object.keys(menu.features).length?{menu,client}:undefined);
    }).catch(()=>{if(active)set(undefined);});
    void load();
    window.addEventListener("focus",load);
    return ()=>{active=false;window.removeEventListener("focus",load);};
  },[client]);
  return state?.client===client?state?.menu:undefined;
}

async function encode(file:File){
  if(!file.size||file.size>8*1024*1024)throw Error();
  const data=await new Promise<string>((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve(String(reader.result).split(",")[1]);
    reader.onerror=reject;reader.readAsDataURL(file);
  });
  return {name:file.name,data};
}

export function WorksDesk({client,menu,draft,docs,close,insert,collections}:Props){
  const mailbox=useMailbox(client), grant=mailbox.works;
  const available=Object.keys(menu.features).filter(k=>!["post_files","body","download"].includes(k)&&(k!=="remind"||collections));
  const [op,select]=useState(available.includes(draft.feature)?draft.feature:available[0]);
  const [data,set]=useState<Record<string,string>>({
    day:draft.day||new Date(Date.now()+9*3600000).toISOString().slice(0,10),
    title:draft.title||"",body:draft.body||"",to:draft.target||"",query:draft.target||"",
    start:draft.start||"",end:draft.end||"",level:"General",
  });
  const [rows,list]=useState<Row[]>([]),[cursor,next]=useState("");
  const [detail,show]=useState<Detail>(),[id,open]=useState("");
  const [proof,confirm]=useState(""),[notice,tell]=useState(""),[busy,lock]=useState(false);
  const [source,choose]=useState(menu.features.directory?"directory":"organization");
  const searchable=!!(menu.features.directory||menu.features.organization);
  const [file,attach]=useState<File>();
  const write=["board","event","bot","send"].includes(op);
  const mail=["send","inbox","mail_search"].includes(op);
  const send=op==="send",direct=send||op==="bot"&&!data.channel;
  const generation=grant?.generation;
  function reset(){list([]);show(undefined);next("");confirm("");tell("");}
  useEffect(reset,[generation]);
  function update(k:string,v:string){
    set({...data,[k]:v});confirm("");tell("");
    if(!write||k==="query"){list([]);next("");show(undefined);}
  }
  async function perform(task:()=>Promise<void>){
    if(busy)return;
    lock(true);tell("");
    try{await task();}
    catch{tell(proof?"처리 결과를 네이버웍스에서 확인하세요. 자동 재전송하지 않습니다.":"입력값, 연결 및 권한을 확인해 주세요.");confirm("");}
    finally{lock(false);}
  }
  const call=(feature:string,fields:object,extra={})=>request(client,"/works","POST",{feature,data:fields,generation,consent:true,...extra});
  function search(more=false){
    void perform(async()=>{
      const result=await call(direct?source:op,{...(!direct?data:{query:data.query}),cursor:more?cursor:""});
      list(more?[...rows,...result.rows]:result.rows);next(result.cursor||"");show(undefined);
      if(!result.rows.length)tell("조회 결과가 없습니다.");
    });
  }
  function submit(){
    void perform(async()=>{
      const fields={...data,to:data.channel?"":data.to,file:send&&file?await encode(file):undefined};
      const result=await call(op,fields,{phase:proof?"confirm":"preview",proof});
      confirm(result.proof||"");
      if(result.state)tell(result.state+" · 네이버웍스에서 결과를 확인하세요.");
    });
  }
  function input(k:string,label:string,type="text"){
    return <label>{label}<input type={type} value={data[k]||""} onChange={e=>update(k,e.target.value)}/></label>;
  }
  function choice(k:string,label:string,values:string[],empty="선택하세요"){
    return <label>{label}<select value={data[k]||""} onChange={e=>update(k,e.target.value)}>
      <option value="">{empty}</option>{values.map(v=><option key={v}>{v}</option>)}</select></label>;
  }
  const results=rows.map((r,i)=>{
    const text=[r.title,r.sender,r.start,r.end,r.location,r.unit,r.name,r.level,r.position,r.email,r.telephone].filter(Boolean).join(" · ");
    return <article key={i}>{text}
      {direct&&r.email&&<button onClick={()=>update("to",send?[data.to,r.email].filter(Boolean).join(";"):r.email!)}>받는 사람 추가</button>}
      {!write&&r.id&&(op==="posts"||menu.features.body)&&<button onClick={()=>void perform(async()=>{
        const result=op==="posts"?await call("posts",{id:r.id,board:data.board}):await call("body",{id:r.id});
        show({files:[],...result});open(r.id!);
      })}>본문 열기</button>}
      {!write&&!r.id&&<button onClick={()=>insert(text)}>대화 입력란에 넣기</button>}
    </article>;
  });
  return <Modal title="네이버웍스" variant="collection" close={()=>{if(!busy)close();}}>
    <div className="works-desk">
    <fieldset style={proof?{display:"none"}:undefined} disabled={busy||mailbox.busy||!!proof}>
      <label>업무<select aria-label="업무" value={op} onChange={e=>{reset();select(e.target.value);set({day:data.day,level:"General"});attach(undefined);}}>
        {available.map(k=><option key={k} value={k}>{menu.features[k]}</option>)}</select></label>
      {op==="remind"?<button onClick={()=>{close();collections?.();}}>자료 취합에서 요청 선택 후 미제출 기관 재안내</button>:
      mail&&(!grant?.connected||send&&!grant.canSend)?<button onClick={()=>void mailbox.connect(send)}>본인 메일 {send?"발송 권한 ":""}연결</button>:<>
      {op==="executive"&&choice("executive","일정 소유자",menu.executives)}
      {["calendar","executive"].includes(op)&&input("day","조회일 (한국 시간)","date")}
      {op==="mail_search"&&<>
        {input("query","메일 검색어")}
        <label>메일함<select value={data.folder||"inbox"} onChange={e=>update("folder",e.target.value)}>
          <option value="inbox">받은메일함</option><option value="sent">보낸메일함</option><option value="all">전체</option>
        </select></label>
      </>}
      {op==="posts"&&<>{choice("board","게시판",menu.boards)}{input("query","제목 필터 (페이지별, 선택)")}</>}
      {op==="board"&&choice("board","공지 게시판",menu.boards)}
      {op==="bot"&&choice("channel","대화방",menu.channels,"개인에게 보내기")}
      {direct&&input("to",send?"받는 주소 (여러 명은 ; 구분, 개별 발송)":"받는 사람 주소")}
      {direct&&menu.features.directory&&menu.features.organization&&<label>검색 범위<select value={source}
        onChange={e=>{choose(e.target.value);reset();}}><option value="directory">구성원</option><option value="organization">조직</option></select></label>}
      {(["directory","organization","business_contact"].includes(op)||direct&&searchable)&&input("query",(direct?source:op)==="organization"?"조직 이름 또는 주소":"구성원 이름 또는 주소")}
      {(!write||direct&&searchable)&&<>
        <button onClick={()=>search()}>{direct?"받는 사람 검색":"본인 권한으로 조회"}</button>
        {results}{cursor&&<button onClick={()=>search(true)}>더 보기</button>}
      </>}
      {detail&&<article><strong>{detail.title}</strong><pre>{detail.body}</pre>
        {op==="posts"&&menu.features.post_files&&<>
          <button onClick={()=>void perform(async()=>{
            const result=await call("post_files",{board:data.board,id});
            show({...detail,files:result.rows});if(!result.rows.length)tell("첨부파일이 없습니다.");
          })}>첨부 목록 확인</button>
          {detail.files.map(f=><p key={f.id}>{f.name} ({f.size} B)</p>)}
        </>}
        {op!=="posts"&&menu.features.send&&<>
          {detail.sender&&<button onClick={()=>{reset();select("send");set({to:detail.sender!,title:"Re: "+detail.title,level:"General"});}}>보낸 사람에게 새 메일 작성</button>}
          <button onClick={()=>{reset();select("send");set({title:"Fwd: "+detail.title,body:detail.body,level:"General"});}}>본문만 전달할 새 메일 작성</button>
        </>}
        {op!=="posts"&&menu.features.download&&detail.files.map(f=><button key={f.id} onClick={()=>void perform(async()=>{
          const r=await call("download",{id,attachment:f.id});
          const a=document.createElement("a");
          a.href=URL.createObjectURL(new Blob([Uint8Array.from(atob(r.data),c=>c.charCodeAt(0))],{type:"application/octet-stream"}));
          a.download=f.name.replace(/[\\/\x00-\x1f]/g,"_");a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
        })}>{f.name} 내려받기 ({f.size} B)</button>)}
        <button onClick={()=>insert(detail.title+"\n"+detail.body)}>본문을 대화 입력란에 넣기</button>
      </article>}
      {write&&<>
        {op==="event"&&<>{input("start","시작 (한국 시간)","datetime-local")}{input("end","종료","datetime-local")}{input("location","장소")}</>}
        {op!=="bot"&&input("title","제목")}
        <label>내용<textarea rows={5} value={data.body||""} onChange={e=>update("body",e.target.value)}/></label>
        {send&&<>{choice("level","보안 등급",["General","Restricted","Confidential","Non-business"])}
          <label>첨부 1개 · 최대 8 MiB<input type="file" onChange={e=>{attach(e.target.files?.[0]);e.target.value="";}}/></label>
          {docs.filter(d=>!d.archived).map(d=><button key={d.id} onClick={()=>void perform(async()=>{
            const r=await fetch(client.apiRoot+"/files/"+encodeURIComponent(d.id)+"/download",{headers:client.headers,redirect:"error"});
            if(!r.ok)throw Error();
            attach(new File([await r.blob()],d.name));
          })}>대화 문서 선택 · {d.name}</button>)}
          {file&&<button onClick={()=>attach(undefined)}>첨부 해제 · {file.name} ({file.size} B)</button>}</>}
        {!proof&&<button onClick={submit}>실행 전 확인</button>}
      </>}
      </>}
    </fieldset>
    {proof&&<article><strong>{menu.features[op]} · 실행 전 확인</strong>
      {direct&&<p>받는 사람 · {data.to}</p>}
      {op==="bot"&&data.channel&&<p>대화방 · {data.channel}</p>}
      {op==="board"&&<p>게시판 · {data.board} (공지)</p>}
      {op==="event"&&<p>내 비공개 일정 · {data.start} ~ {data.end} (한국 시간)<br/>{data.location}</p>}
      {send&&<p>보안 등급 · {data.level} / 개별 발송</p>}
      {send&&<p>첨부 · {file?file.name+" ("+file.size+" B)":"없음"}</p>}
      {op!=="bot"&&<h3>{data.title}</h3>}
      <pre>{data.body}</pre>
      <small>5분 안에 확인하세요. 실행 후에는 취소할 수 없습니다.</small>
      <button disabled={busy} onClick={()=>confirm("")}>수정</button>
      <button disabled={busy} onClick={submit}>확인하고 {send||op==="bot"?"발송":op==="board"?"게시":"등록"}</button></article>}
    <div role="status">{busy?"처리 중…":notice||mailbox.error}</div>
    <small>조회 결과는 자동으로 AI에 전달되지 않습니다. 입력란에 넣은 자료는 전송 전에 확인하세요.</small>
    </div>
  </Modal>;
}
