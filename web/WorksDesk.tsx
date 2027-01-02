import {useState,useEffect} from "react";
import {request,type TeamClient} from "./Teams";
import {Modal} from "./ui";
import {useMailbox} from "./WorksMail";
import type {Doc} from "./chatTypes";
import "./worksDesk.css";

export type WorksDraft={feature:string;target?:string;title?:string;body?:string;day?:string;start?:string;end?:string};
type Menu={features:Record<string,string>;boards:string[];channels:string[];executives:string[]};
type Row={eventId?:string;description?:string;level?:string;position?:string;telephone?:string;name?:string;unit?:string;email?:string;id?:string;title?:string;start?:string;end?:string;sender?:string;location?:string};
type Detail={analysis?:string;sender?:string;title:string;body:string;cursor?:string;files:{id:string;name:string;size:number;timed?:boolean;cursor?:string}[]};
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
  const available=Object.keys(menu.features).filter(k=>!["post_files","body","download","big_download","reply","forward","post_upload","post_download","event_update","event_delete"].includes(k)&&(k!=="remind"||collections));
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
  const [preview,review]=useState<Record<string,string>>({});
  const quoting=op==="reply"||op==="forward",send=op==="send"||quoting;
  const bot=op==="bot"||op==="bot_file",upload=op==="post_upload"||op==="bot_file";
  const event=op==="event"||op==="event_update",removing=op==="event_delete";
  const write=send||bot||event||removing||upload||op==="board";
  const mail=send||op==="inbox"||op==="mail_search",direct=(send&&op!=="reply")||(bot&&!data.channel);
  function begin(feature:string,fields:Record<string,string>={}){
    reset();select(feature);attach(undefined);review({});
    set({day:data.day||new Date(Date.now()+9*3600000).toISOString().slice(0,10),level:"General",...fields});
  }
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
      const fields={...data,to:data.channel?"":data.to,file:(send||upload)&&file?await encode(file):undefined};
      const result=await call(op,fields,{phase:proof?"confirm":"preview",proof});
      confirm(result.proof||"");
      review(result.preview||{});
      if(result.state){
        begin(removing||op==="event_update"?"calendar":op==="post_upload"?"posts":quoting?(menu.features.inbox?"inbox":"mail_search"):op);
        tell(result.state+" · 네이버웍스에서 결과를 확인하세요.");
      }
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
      {op==="calendar"&&r.eventId&&<>
        {menu.features.event_update&&<button onClick={()=>begin("event_update",{id:r.eventId!,title:r.title||"",
          start:r.start?.slice(0,16)||"",end:r.end?.slice(0,16)||"",location:r.location||"",body:r.description||""})}>일정 수정</button>}
        {menu.features.event_delete&&<button onClick={()=>begin("event_delete",{id:r.eventId!,title:r.title||"",start:r.start||"",end:r.end||""})}>일정 삭제</button>}
      </>}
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
      <label>업무<select aria-label="업무" value={op} onChange={e=>begin(e.target.value)}>
        {[...new Set([...available,op])].map(k=><option key={k} value={k}>{menu.features[k]}</option>)}</select></label>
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
      {bot&&choice("channel","대화방",menu.channels,"개인에게 보내기")}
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
            const cursor=detail.cursor||"";
            const result=await call("post_files",{board:data.board,id,cursor});
            const files=result.rows.map((row:object)=>({...row,cursor}));
            show({...detail,cursor:result.cursor,files:cursor?[...detail.files,...files]:files});
            if(!files.length)tell("첨부파일이 없습니다.");
          })}>{detail.cursor?"첨부 더 보기":"첨부 목록 확인"}</button>
        </>}
        {op==="posts"&&menu.features.post_upload&&<button onClick={()=>begin("post_upload",{id,board:data.board,title:detail.title})}>게시글 파일 추가</button>}
        {op!=="posts"&&<>
          {detail.sender&&menu.features.reply&&<button onClick={()=>begin("reply",{id,title:detail.title,to:detail.sender!})}>원문 기반 답장</button>}
          {menu.features.forward&&<button onClick={()=>begin("forward",{id,title:detail.title})}>원문 전달</button>}
        </>}
        {detail.files.map(f=>{
          const feature=op==="posts"?"post_download":f.timed?"big_download":"download";
          const table=/\.(csv|xlsx)$/i.test(f.name);
          return <div key={id+"-"+f.id}><span>{f.name} ({f.size} B)</span>
          {menu.features[feature]&&<button onClick={()=>void perform(async()=>{
          const r=await call(feature,{id,board:data.board,attachment:f.id,cursor:f.cursor});
          const a=document.createElement("a");
          a.href=URL.createObjectURL(new Blob([Uint8Array.from(atob(r.data),c=>c.charCodeAt(0))],{type:"application/octet-stream"}));
          a.download=f.name.replace(/[\\/\p{Cc}]/gu,"_");a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
        })}>{f.name} 내려받기{f.timed?" (기한부)":""}</button>}
          {table&&menu.features[feature]&&f.size<=8*1024*1024&&<>
            <label>수치 열 (선택)<input id={"numeric-"+f.id}/></label>
            <label>그룹 열 (선택)<input id={"group-"+f.id}/></label></>}
          {menu.features[feature]&&f.size<=8*1024*1024&&/\.(txt|md|csv|xlsx|tsv|json|hwp|hwpx|docx|pptx|pdf)$/i.test(f.name)&&
          <button onClick={()=>void perform(async()=>{
            show({...detail,analysis:undefined});
            const column=(key:string)=>table?(document.getElementById(key+f.id) as HTMLInputElement).value.trim():undefined;
            const r=await call(feature,{id,board:data.board,attachment:f.id,cursor:f.cursor,
              numeric_column:column("numeric-"),group_by:column("group-")},{analyze:true});
            const source=op==="posts"?"게시판 · "+data.board:"메일";
            const lines=r.excerpts.map((b:{location:string;text:string})=>"["+b.location+"] "+b.text);
            show({...detail,analysis:[source+" · "+detail.title,"첨부 문서 · "+r.filename+
              (r.partial?" (일부만 추출됨)":""),...lines].join("\n")});
          })}>{f.name} 내용 분석</button>}</div>;})}
        {detail.analysis&&<section><strong>첨부 내용 미리보기</strong><pre>{detail.analysis}</pre>
          <button onClick={()=>insert(detail.analysis!)}>첨부 내용을 대화 입력란에 넣기</button></section>}
        <button onClick={()=>insert(detail.title+"\n"+detail.body)}>본문을 대화 입력란에 넣기</button>
      </article>}
      {write&&<>
        {event&&<>{input("start","시작 (한국 시간)","datetime-local")}{input("end","종료","datetime-local")}{input("location","장소")}</>}
        {quoting&&<p>{data.title} {op==="reply"&&" · "+data.to}<br/>일반 메일로 원문을 인용합니다. 기존 첨부파일은 제외됩니다.</p>}
        {removing&&<p>{data.title} · {data.start} ~ {data.end}</p>}
        {op==="post_upload"&&<p>{data.board} · {data.title}</p>}
        {(event||op==="board"||op==="send")&&input("title","제목")}
        {!upload&&!removing&&<>
        <label>내용<textarea rows={5} value={data.body||""} onChange={e=>update("body",e.target.value)}/></label></>}
        {send&&choice("level","보안 등급",["General","Restricted","Confidential","Non-business"])}
        {(send||upload)&&<>
          <label>첨부 1개 · 최대 8 MiB<input type="file" aria-label="첨부 1개 · 최대 8 MiB" onChange={e=>{attach(e.target.files?.[0]);e.target.value="";}}/></label>
          {docs.filter(d=>!d.archived).map(d=><button key={d.id} onClick={()=>void perform(async()=>{
            const r=await fetch(client.apiRoot+"/files/"+encodeURIComponent(d.id)+"/download",{headers:client.headers,redirect:"error"});
            if(!r.ok)throw Error();
            attach(new File([await r.blob()],d.name));
          })}>대화 문서 선택 · {d.name}</button>)}
          {file&&<button onClick={()=>attach(undefined)}>첨부 해제 · {file.name} ({file.size} B)</button>}</>}
        {!proof&&<button disabled={upload&&!file} onClick={submit}>실행 전 확인</button>}
      </>}
      </>}
    </fieldset>
    {proof&&<article><strong>{menu.features[op]} · 실행 전 확인</strong>
      {(direct||quoting)&&<p>받는 사람 · {preview.to||data.to}</p>}
      {bot&&data.channel&&<p>대화방 · {data.channel}</p>}
      {op==="board"&&<p>게시판 · {data.board} (공지)</p>}
      {op==="post_upload"&&<p>{preview.board} · {preview.title} (글 번호 {preview.id})</p>}
      {(op==="event_update"||removing)&&<><strong>기존 일정 · {preview.title}</strong>
        <p>{preview.start} ~ {preview.end} · {preview.location}</p><pre>{preview.body}</pre></>}
      {event&&<p>내 비공개 일정 · {data.start} ~ {data.end} (한국 시간)<br/>{data.location}</p>}
      {send&&<p>보안 등급 · {data.level} / 개별 발송</p>}
      {(send||upload)&&<p>첨부 · {file?file.name+" ("+file.size+" B)":"없음"}</p>}
      {!upload&&!removing&&<>{!bot&&<h3>{preview.title&&quoting?preview.title:data.title}</h3>}
      <pre>{quoting?preview.body:data.body}</pre></>}
      <small>5분 안에 확인하세요. 실행 후에는 취소할 수 없습니다.</small>
      <button disabled={busy} onClick={()=>confirm("")}>수정</button>
      <button disabled={busy} onClick={submit}>확인하고 {send||bot?"발송":op==="board"?"게시":removing?"삭제":op==="event_update"?"수정":upload?"첨부":"등록"}</button></article>}
    <div role="status">{busy?"처리 중…":notice||mailbox.error}</div>
    <small>조회 결과는 자동으로 AI에 전달되지 않습니다. 입력란에 넣은 자료는 전송 전에 확인하세요.</small>
    </div>
  </Modal>;
}
