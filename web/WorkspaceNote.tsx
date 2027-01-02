import {createPortal} from "react-dom";
import {NoteTools} from "./NoteTools";
import {Modal} from "./ui";
import {lazy,Suspense,useEffect, useLayoutEffect, useRef, useState} from "react";
import type {TeamClient} from "./Teams";

const Preview=lazy(()=>import("./NotePreview"));
export type NoteTask={prompt:string;revision?:string};
const summarize="이 업무공간의 메모와 관련 자료를 바탕으로 현재 업무 현황을 정리해 줘. 기존 결정과 일정을 유지하고, 진행 상황과 남은 할 일을 구분해서 메모에 넣을 내용만 간단한 마크다운으로 작성해 줘.";
const report="이 업무공간의 메모와 관련 자료를 바탕으로 한글 보고서를 작성해 줘. 확정된 내용과 일정을 유지하고 제안 사항은 구분해 줘.";
type Target={space:string}|{team:string};
type Note={text:string;revision:string;writable:boolean;shared:boolean};
const limit=4000;
// Publish an invalidation only. Each tab reads its own authorized target.
const noteSignal="onai-note-changed";
const conflict="다른 곳에서 먼저 수정했습니다.";
async function request(client:TeamClient,target:Target,update?:Pick<Note,"text"|"revision">):Promise<Note>{
  const response=await fetch(client.apiRoot+"/workspace-note",{
    method:"POST",headers:{...client.headers,"Content-Type":"application/json"},
    body:JSON.stringify({...target,...update}),keepalive:!!update
  });
  if(!response.ok)throw new Error(response.status===409?conflict:response.status===403||response.status===404?"업무공간 권한을 확인하세요.":"메모를 저장하지 못했습니다.");
  const saved=await response.json();
  if(update){
    try{localStorage.setItem(noteSignal,crypto.randomUUID());}catch{/* Optional in private browsing. */}
  }
  return saved;
}

export async function appendNote(client:TeamClient,space:string,selection:string){
  const note=await request(client,{space});
  if(note.shared&&!confirm("공유 업무공간의 구성원도 이 내용을 볼 수 있습니다. 선택한 글을 추가할까요?"))return false;
  const text=[note.text,selection].filter(Boolean).join("\n");
  if(text.length>limit)throw Error("메모는 4,000자까지 가능합니다. 내용을 줄여 주세요.");
  await request(client,{space},{text,revision:note.revision});
  return true;
}

// Keep unsaved text in the signed-in session only, including across folder switches.
type Draft={note:Note;text:string;pending?:Promise<void>;error?:string};
const sessions=new WeakMap<object,Map<string,Draft>>();
export function WorkspaceNote({client,target,ask}:{client:TeamClient;target:Target;ask?:(task:NoteTask)=>void}){
  const [editing,edit]=useState(false);
  const [firstEntry,setFirstEntry]=useState(false);
  const identity=client.drafts??client.headers;
  const key=JSON.stringify(target);
  const [draft,setDraft]=useState<Draft>();
  const [status,setStatus]=useState("");
  const [retry,reload]=useState(0);
  const field=useRef<HTMLTextAreaElement>(null);
  const save=useRef<()=>Promise<Note|undefined>>(async()=>undefined);
  const [starting,setStarting]=useState(false);
  const root=useRef<HTMLElement>(null);
  const done=()=>{void save.current();edit(false);};
  useEffect(()=>{
    if(!editing){setFirstEntry(false);return;}
    const outside=(e:MouseEvent)=>{
      if(root.current&&!e.composedPath().includes(root.current))edit(false);
    };
    // Wait for the actual click so collapsing the editor cannot move its target.
    document.addEventListener("click",outside);
    return ()=>document.removeEventListener("click",outside);
  },[editing]);
  useEffect(()=>{
    let alive=true;
    let timer:number;
    const cache=sessions.get(identity)??new Map<string,Draft>();
    sessions.set(identity,cache);
    const render=(d:Draft,message:string)=>{
      if(alive){setDraft({...d});setStatus(message);}
    };
    async function flush(d:Draft){
      clearTimeout(timer);
      if(d.pending||d.error||d.text===d.note.text)return;
      d.pending=request(client,target,{revision:d.note.revision,text:d.text}).then(note=>{
        d.note=note;
        if(note.text===d.text)cache.delete(key);
      }).catch(e=>{d.error=e.message;}).finally(()=>{d.pending=undefined;});
      await d.pending;
      render(d,d.error?"":d.note.text===d.text?"저장됨":"저장 중…");
      if(!d.error&&d.note.text!==d.text)void flush(d);
    }
    let refresh:undefined|(()=>Promise<void>);
    let generation=0;
    const onStorage=(event:StorageEvent)=>{
      if(event.key!==noteSignal)return;
      generation++;
      void refresh?.();
    };
    window.addEventListener("storage",onStorage);
    async function start(){
      const cached=cache.get(key);
      while(cached?.pending)await cached.pending;
      if(!alive)return;
      const d:Draft=cache.get(key)??await request(client,target).then(note=>({note,text:note.text}));
      if(!alive)return;
      refresh=async()=>{
        const stamp=generation;
        const revision=d.note.revision;
        if(d.pending)await d.pending;
        if(!alive||generation!==stamp)return;
        try{
          const latest=await request(client,target);
          if(!alive||stamp!==generation||d.pending||revision!==d.note.revision)return;
          if(latest.revision===d.note.revision&&latest.writable===d.note.writable)return;
          if(d.error||d.text!==d.note.text){
            clearTimeout(timer);
            d.error=conflict;
            cache.set(key,d);
            render(d,"");
            return;
          }
          d.note=latest;
          d.text=latest.text;
          render(d,"다른 탭에서 저장한 메모를 불러왔습니다.");
        }catch{
          if(alive&&stamp===generation)setStatus("최신 메모를 확인하지 못했습니다.");
        }
      };
      render(d,"");
      if(generation)void refresh();
      save.current=async()=>{
        await flush(d);
        while(d.pending)await d.pending;
        return alive&&!d.error&&d.note.text===d.text?d.note:undefined;
      };
      change.current=(text:string)=>{
        if(!d.note.writable)return;
        d.text=text;
        cache.set(key,d);
        if(!d.pending&&text===d.note.text)cache.delete(key);
        render(d,d.error||text===d.note.text?"":"저장 중…");
        clearTimeout(timer);
        timer=window.setTimeout(()=>void flush(d),650);
      };
    }
    setDraft(undefined);setStatus("");
    void start().catch(()=>{if(alive)setStatus("메모를 불러오지 못했습니다.");});
    const onHide=()=>save.current();
    window.addEventListener("pagehide",onHide);
    return ()=>{alive=false;window.removeEventListener("storage",onStorage);window.removeEventListener("pagehide",onHide);save.current();save.current=async()=>undefined;};
  },[identity,key,retry]);
  const change=useRef<(text:string)=>void>(()=>{});
  useLayoutEffect(()=>{
    const el=field.current;
    if(!el)return;
    const fit=()=>{el.style.height="auto";el.style.height=el.scrollHeight+2+"px";};
    fit();window.addEventListener("resize",fit);
    return ()=>window.removeEventListener("resize",fit);
  },[draft?.text,editing]);
  if(!draft)return status?<button className="team-link" onClick={()=>reload(n=>n+1)}>{status} 다시 시도</button>:null;
  if(!draft.note.writable&&!draft.text)return null;
  async function start(prompt:string){
    if(!ask||starting)return;
    setStarting(true);
    try{
      const saved=await save.current();
      if(saved?.text.trim())ask({prompt,revision:prompt===summarize?saved.revision:undefined});
    }finally{setStarting(false);}
  }
  const emptySpace="space" in target&&(!draft.text||(editing&&firstEntry));
  return <section ref={root} className="workspace-note">
    {emptySpace&&<div className="note-intro">
      <strong>업무 메모</strong>
      <span>이 공간에서 진행할 일이나 목표를 적어 보세요. 자동으로 저장됩니다.</span>
    </div>}
    {editing&&<NoteTools field={field} change={change.current} done={done}/>}
    {editing||!draft.text?
      <textarea ref={field} aria-label="업무공간 메모" rows={editing||emptySpace?3:1} maxLength={limit} autoFocus={editing}
        placeholder={emptySpace?"예) 금요일까지 부서별 의견을 모아 회의 안건 정리":"일정이나 할 일을 메모하세요"} value={draft.text} onFocus={()=>{if(!editing)setFirstEntry(!draft.text);edit(true);}}
        onKeyDown={e=>{
          if(e.nativeEvent.isComposing||e.key!=="Enter"||e.shiftKey||e.altKey)return;
          if(e.ctrlKey||e.metaKey){e.preventDefault();done();return;}
          const el=e.currentTarget,pos=el.selectionStart;
          if(pos!==el.selectionEnd||pos<el.value.length&&el.value[pos]!=="\n")return;
          const line=el.value.slice(0,pos).split("\n").pop()!;
          const item=line.match(/^(\s*[-*+] +)(\[[xX ]\] +)?(.*)$/);
          if(!item)return;
          const next=item[3].trim()?"\n"+item[1]+(item[2]?"[ ] ":""):"";
          if(el.value.length+next.length>limit)return;
          e.preventDefault();
          el.setRangeText(next,next?pos:pos-line.length,pos,"end");
          change.current(el.value);
        }}
        onChange={e=>change.current(e.currentTarget.value)} onBlur={()=>save.current()}/>
      :<>
        <div className={draft.note.writable?"note-clickable":undefined} onClick={e=>{
          if(!draft.note.writable||!(e.target instanceof Element)||e.target.closest("a,input,button")||window.getSelection()?.toString())return;
          edit(true);
        }}>
        <Suspense fallback={<div className="note-preview">{draft.text}</div>}>
          <Preview text={draft.text} change={draft.note.writable?change.current:undefined}/>
        </Suspense>
        </div>
      </>}
    {draft.note.writable&&!!draft.text.trim()&&<div className="note-tools note-actions">
      {ask&&<>
        <button disabled={!!draft.error||starting} onClick={()=>start(summarize)}>현황 정리</button>
        <button disabled={!!draft.error||starting} onClick={()=>start(report)}>보고서 작성</button>
      </>}
      {!editing&&<button onClick={()=>edit(true)}>메모 편집</button>}
    </div>}
    {draft.error?<div role="alert">{draft.error} 입력한 글은 이 창에 남아 있습니다.
      <button onClick={()=>{
        if(!confirm("입력한 내용을 버리고 최신 메모를 불러올까요?"))return;
        sessions.get(identity)?.delete(key);edit(false);reload(n=>n+1);
      }}>최신 메모 열기</button>
      {draft.error===conflict?<button onClick={()=>{edit(true);requestAnimationFrame(()=>field.current?.select());}}>내 글 전체 선택</button>:
        <button onClick={()=>{const d=sessions.get(identity)?.get(key);if(d){d.error=undefined;save.current();}}}>다시 저장</button>}
    </div>:<small role="status">{[draft.note.shared?"구성원과 공유":"",draft.note.writable?status:"읽기 전용",draft.text.length>=3800?draft.text.length+" / 4,000":""].filter(Boolean).join(" · ")}</small>}
  </section>;
}

// Approval and immediate undo both require the exact revision being reviewed.
export function NoteReview({client,space,revision,text}:{client:TeamClient;space:string;revision:string;text:string}){
  const [review,show]=useState<Note>();
  const [undo,setUndo]=useState<Pick<Note,"revision"|"text">>();
  const [busy,setBusy]=useState(false);
  const [message,say]=useState("");
  async function run(action:()=>Promise<void>){
    setBusy(true);say("");
    try{await action();}catch(e){show(undefined);say(e instanceof Error?e.message:"메모를 확인해 주세요.");}
    finally{setBusy(false);}
  }
  return <>
    {undo?<button disabled={busy} onClick={()=>run(async()=>{
      await request(client,{space},undo);
      setUndo(undefined);say("이전 메모로 되돌렸습니다.");
    })}>메모 변경 취소</button>:
    !message&&<button disabled={busy} onClick={()=>run(async()=>{
      const note=await request(client,{space});
      if(note.revision!==revision)throw Error("업무 메모가 변경됐습니다. 최신 메모로 다시 정리해 주세요.");
      if(text.length>limit)throw Error("4,000자를 초과했습니다. 필요한 부분만 선택해 추가하세요.");
      show(note);
    })}>메모 변경안 보기</button>}
    {message&&<small role="status">{message}</small>}
    {review&&createPortal(<Modal title="업무 메모 변경안" variant="note-review" close={()=>{if(!busy)show(undefined);}}>
      <div className="panel-body">
        <Suspense fallback="불러오는 중…">
          <b>현재 메모</b><Preview text={review.text}/>
          <b>변경할 메모</b><Preview text={text}/>
        </Suspense>
        {review.shared&&<p>변경한 메모는 이 업무공간 구성원에게도 보입니다.</p>}
        <footer>
          <button className="secondary" disabled={busy} onClick={()=>show(undefined)}>취소</button>
          <button className="primary" disabled={busy} onClick={()=>run(async()=>{
            const saved=await request(client,{space},{text,revision});
            setUndo({revision:saved.revision,text:review.text});show(undefined);say("메모에 반영했습니다.");
          })}>메모에 반영</button>
        </footer>
      </div>
    </Modal>,document.body)}
  </>;
}
