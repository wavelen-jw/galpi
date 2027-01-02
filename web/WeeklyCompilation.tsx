import {useEffect, useRef, useState} from "react";
import type {HostAccess} from "./onedit";
import {explain, hostApi} from "./onedit";
import type {WritingChoice, WritingFiles} from "./WritingSkills";
import {compilation,type NativePlugin} from "./nativePlugin";
import {Icon} from "./ui";

export type Review = {
  mode?:"sections";
  pages:number; files:{start:number;pages:number;body:string[];issues:string[];
    before?:{mark:string;pt:number;standard:number}[]}[];
  difference?:{page:number;mergedPage:number;shiftY?:number};error?:string;failed?:number|null;sha256?:string;hwpx?:string;
};
const reasons:Record<string,string>={
  media:"그림을 확인할 수 없습니다. 문서 안에 포함된 PNG·JPEG 그림을 사용하세요.",
  page_number:"쪽 번호를 포함한 문서입니다.",
  cover:"요약이 한 쪽에 들어가지 않습니다. 원문은 그대로 두고 요약만 줄인 뒤 다시 합쳐 주세요.",
  open:"한 구역의 열 수 있는 HWPX인지 확인하세요.",
  structure:"일부 구성 요소를 그대로 옮길 수 없습니다. 쪽 번호·머리말·필드 등이 없는 단일 구역 본문과 일반 표를 사용하세요.",
  paper:"용지 또는 여백이 다릅니다. 구역별 합치기를 선택하세요.",
  sections:"구역별 합치기에서 쪽 배치나 원문 보존을 확인할 수 없습니다.",
  export:"합친 파일을 저장할 수 없습니다. 문서의 크기와 서식을 확인하세요.",
  reopen:"합친 파일을 다시 열 수 없습니다. 문서의 크기와 서식을 확인하세요.",
  pagination:"다시 열었을 때 쪽 수나 문단 수가 달라졌습니다.",
  spacing:"다시 열었을 때 문단 위아래 간격이나 줄간격이 원본과 달라졌습니다.",
  render:"다시 열었을 때 이 문서의 조판이 달라졌습니다.",
};
const ext = (name:string)=>/\.hwpx$/i.test(name);

type Part = {id:string;version:number;name?:string};

export async function weeklyBundle(auth:HostAccess, workspace:string, files:Part[], cover?:Part & {turn:string}, separate=false) {
  const {hwpx,...report}=await hostApi<Review>(auth,"weekly-compile",{files:files.map(({id,version})=>({id,version})),workspace,cover,mode:separate?"sections":undefined});
  if (report.error) {
    const n=report.failed;
    const where=n==null ? "" : cover && n===0 ? "첫 쪽 요약 · " : (n+(cover?0:1))+"번째 문서 · ";
    const part=n==null ? undefined : files[n-(cover?1:0)];
    const diff=report.difference;
    const shift=diff?.shiftY;
    const note=diff ? "원본 "+diff.page+"쪽과 합친 문서 "+diff.mergedPage+"쪽의 "+
      (shift ? "첫 글자 위치가 "+Math.abs(shift)+"px "+(shift<0?"위":"아래")+"로 달라졌습니다." : "배치가 다릅니다.") :
      reasons[report.error] || "원문 대조에 실패했습니다.";
    const next=["render","spacing","pagination"].includes(report.error)
      ? " 제목과 첫 문단 간격을 확인하거나 해당 문서를 목록에서 제외한 뒤 다시 시도하세요." : "";
    throw Error(where+(part?(part.name ? part.name+" · ":"")+"v"+part.version+" · ":"")+note+" 합친 문서를 만들지 않았습니다."+next);
  }
  if (!hwpx || !report.sha256 || report.files.length!==files.length+(cover?1:0) ||
      (cover && report.files[0].pages!==1)) throw Error("editor_weekly_integrity");
  const bytes=Uint8Array.from(atob(hwpx),c=>c.charCodeAt(0));
  const digest=await crypto.subtle.digest("SHA-256",bytes);
  if (Array.from(new Uint8Array(digest),n=>n.toString(16).padStart(2,"0")).join("")!==report.sha256)
    throw Error("editor_weekly_integrity");
  const file=new File([bytes],cover?"합친 문서_요약 포함.hwpx":"합친 문서.hwpx",{type:"application/hwp+zip"});
  return {report,file};
}

export function WeeklyCompilation({files,auth,open,download,pick,backToChat}:{
  backToChat:()=>void;
  files:WritingFiles;auth:HostAccess;open:(id:string,name:string)=>void;download:(file:Blob,name:string)=>void;
  pick:(choice:WritingChoice)=>void;
}) {
  const [method,setMethod]=useState<NativePlugin>();
  const [summaryError,warn]=useState("");
  useEffect(()=>{
    const request=new AbortController();
    setMethod(undefined);warn("");
    hostApi<NativePlugin[]>(auth,"native-plugins",{},request.signal).then(items=>{
      const current=items.find(compilation);
      if(!current)throw Error("editor_writing_changed");
      if(!request.signal.aborted)setMethod(current);
    }).catch(()=>{if(!request.signal.aborted)warn("첫 쪽 요약을 불러오지 못했습니다. 파일 합치기를 다시 열어 주세요.");});
    return ()=>request.abort();
  },[auth]);
  const picker=useRef<HTMLInputElement>(null);
  const alive=useRef(true);
  useEffect(()=>{alive.current=true;return ()=>{alive.current=false;};},[]);
  const previous=files.weekly.current;
  const [order,setOrder]=useState(()=>previous?.order ?? files.files.filter(f=>ext(f.name)).map(f=>f.id));
  const [separate,setSeparate]=useState(previous?.review?.mode==="sections");
  const [progress,setProgress]=useState("");
  const [error,setError]=useState("");
  const [skipped,notice]=useState<string[]>(previous?.skipped ?? []);
  const [review,setReview]=useState<Review|undefined>(previous?.review);
  const [output,setOutput]=useState<File|undefined>(previous?.output);
  useEffect(()=>{
    files.weekly.current={order,review,output,skipped};
  },[files.weekly,order,review,output,skipped]);
  const actions=useRef<HTMLDivElement>(null);
  useEffect(()=>{ if(output) actions.current?.scrollIntoView({block:"nearest"}); },[output]);
  const busy=!!progress || files.pending;
  const originals=new Map(files.originals.map(f=>[f.id,f]));
  const available=files.originals.filter(f=>!order.includes(f.id));
  const missing=order.some(id=>!originals.has(id));
  const restricted=order.some(id=>!originals.get(id)?.approved && !originals.get(id)?.pending);
  const partial=order.some(id=>originals.get(id)?.status!=="extracted");
  const names=order.map(id=>originals.get(id)?.name.normalize("NFC"));
  const duplicates=names.some((name,i)=>name && names.indexOf(name)!==i);
  const change=(next:string[])=>{
    setOrder(next); setReview(undefined); setOutput(undefined); setError("");
  };
  const swap=(at:number,offset:number)=>{
    const next=[...order];
    [next[at],next[at+offset]]=[next[at+offset],next[at]];
    change(next);
  };
  const add=async (batch:File[])=>{
    const ids=[...order], failures:string[]=[];
    for (const [i,file] of batch.entries()) {
      if (!alive.current) return;
      if (!ext(file.name)) {failures.push(file.name+" · HWPX만 가능합니다.");continue;}
      setProgress("문서 추가 중 · "+(i+1)+"/"+batch.length);
      try {
        const id=await files.keep(file);
        if (!ids.includes(id)) ids.push(id);
        else failures.push(file.name+" · 이미 추가한 문서입니다.");
      } catch(err){failures.push(file.name+" · "+explain(err));}
    }
    change(ids); notice(previous=>[...previous,...failures]); setProgress("");
  };
  async function compile(){
    if (duplicates && !window.confirm("같은 이름의 문서가 있습니다. 버전과 순서를 확인했나요? 모두 포함해 합칩니다.")) return;
    change(order); setProgress("원문과 합친 문서의 서식을 확인하는 중…");
    try {
      const items=order.map(id=>({id,version:originals.get(id)!.version,name:originals.get(id)!.name}));
      const {report,file}=await weeklyBundle(auth,files.workspace,items,undefined,separate);
      setReview(report);setOutput(file);
    } catch(err){setError(explain(err));}
    finally {setProgress("");}
  }
  async function keep(file:File){
    setProgress("합친 문서 저장 중…");setError("");
    try {
      const id=await files.keep(file);
      if (alive.current) open(id,file.name);
    } catch(err){setError(explain(err));}
    finally {setProgress("");}
  }
  return <div className="weekly-compile">
    <p className="merge-lead">한글 문서(HWPX)를 2개 이상 선택하세요.</p>
    <div className="merge-sources">
      <input ref={picker} type="file" aria-label="합칠 한글 문서 추가" hidden multiple accept=".hwpx" onChange={e=>{
        const items=Array.from(e.target.files||[]);e.target.value="";
        if(items.length)void add(items);
      }}/>
      <button className="secondary" disabled={busy} onClick={()=>picker.current?.click()}><Icon name="clip" size={16}/>내 기기에서 추가</button>
      <select aria-label="업무공간에서 추가" disabled={busy||!available.length} value="" onChange={e=>{if(e.target.value)change([...order,e.target.value]);}}>
        <option value="">{available.length?"저장한 한글 문서 추가":files.originals.length?"모두 추가했습니다":"선택 가능한 HWPX 없음"}</option>
        {[true,false].map(scoped=>{
          const rows=available.filter(f=>!!f.workspace===scoped);
          return rows.length>0&&<optgroup key={String(scoped)} label={scoped?"현재 업무공간":"미분류"}>
            {rows.map(f=><option key={f.id} value={f.id}>{f.name} · v{f.version}{f.status==="empty"?" · 본문 색인 없음":""}</option>)}
          </optgroup>;
        })}
      </select>
    </div>
    <small className="merge-hint">{files.workspace?"현재 업무공간과 미분류의 개인 HWPX를 선택할 수 있습니다.":"미분류의 개인 HWPX가 표시됩니다. 다른 공간의 문서는 해당 공간에서 대화를 시작한 뒤 추가하세요."} 기기에서 추가한 원본은 업무공간에 저장됩니다.</small>
    <label>합치기 방식 <select disabled={busy} value={separate?"sections":"original"} onChange={e=>{setSeparate(e.target.value==="sections");change(order);}}>
      <option value="original">원본 유지 · 같은 용지와 여백</option>
      <option value="sections">구역별 합치기 · 문서마다 새 쪽에서 시작</option>
    </select></label>
    {separate&&<small>문서별 용지·여백을 유지합니다. 저장 전후 원문과 배치가 일치할 때만 결과를 제공합니다. 첫 쪽 요약은 원본 유지에서만 지원합니다.</small>}
    {order.length>0 && <h4>합칠 순서 · {order.length}개</h4>}
    {duplicates && <p role="alert">같은 이름의 문서가 있습니다. 버전과 순서를 확인하세요.</p>}
    <ol className="weekly-list" aria-label="합칠 순서">
      {order.map((id,i)=>{
        const f=originals.get(id), r=review?.files[i],name=f?.name || files.files.find(x=>x.id===id)?.name || "사용할 수 없는 원본";
        return <li key={id}>
          <span className="merge-number">{i+1}</span>
          <div className="merge-name"><b>{name}</b>
            <small>{f?"v"+f.version:"문서를 다시 선택하세요"}{!i&&!separate?" · 서식 기준":""}
              {f?.status==="empty"&&" · 본문 색인 없음 · 원본 합치기만 가능"}
              {r && " · "+r.start+(r.pages>1?"–"+(r.start+r.pages-1):"")+"쪽"}</small>
          </div>
          <div className="weekly-order">
            <button title="위로" aria-label={name+" 위로"} disabled={busy || !i} onClick={()=>swap(i,-1)}><Icon name="down" size={16}/></button>
            <button title="아래로" aria-label={name+" 아래로"} disabled={busy || i===order.length-1} onClick={()=>swap(i,1)}><Icon name="down" size={16}/></button>
            <button title="목록에서 제외" aria-label={name+" v"+f?.version+" · "+(i+1)+"번째 제외"} disabled={busy} onClick={()=>change(order.filter(x=>x!==id))}><Icon name="cross" size={16}/></button>
          </div>
        </li>;
      })}
    </ol>
    {skipped.length>0 && <div className="writing-need">
      <p role="alert">{skipped.join("\n")}</p>
      <button className="secondary" onClick={()=>notice([])}>등록된 목록 확인</button>
    </div>}
    {progress && <p role="status">{progress}</p>}
    {error && <><p role="alert">{error}</p>
      {!missing && !restricted && !partial && order.length>1 && <div className="writing-need">
        <button className="secondary" disabled={busy} onClick={()=>{
          if (files.prepareSummary(order,true)) backToChat();
        }}>내용만 표로 정리</button>
        <small>원본 서식은 합치지 않습니다. 첨부와 질문을 확인한 뒤 채팅에서 전송하세요.</small>
      </div>}
    </>}
    {output && review && !missing ? <>
      <div className="merge-success" role="status">
        <Icon name="check" size={18}/>합치기 완료 · 총 {review.pages}쪽
      </div>
      {summaryError&&<p role="alert">{summaryError}</p>}
      <div className="weekly-actions" ref={actions}>
        <button className="primary" disabled={busy} onClick={()=>download(output,output.name)}><Icon name="download" size={16}/>다운로드</button>
        <button className="secondary" disabled={busy} onClick={()=>void keep(output)}>업무공간에 저장하고 열기</button>
      </div>
      {!separate&&<div className="merge-summary">
        <button className="secondary" disabled={busy || !method || partial} onClick={()=>{
          if (!method || !files.prepareSummary(order)) return;
          pick({spec:{key:method.id,sha256:method.version},title:"파일 합치기 · 첫 쪽 요약",weekly:true,
            files:order,hint:order.length+"개 문서를 한 쪽으로 요약합니다. 원문은 그 뒤에 붙입니다."});
        }}>첫 쪽 요약 추가</button>
        <small>{partial ? "일부 문서의 본문을 다 읽지 못해 요약할 수 없습니다." :
          "채팅에서 전송하면 AI가 첫 쪽에 넣을 요약을 작성합니다."}</small>
      </div>}
    </> : <>
      <details className="merge-help">
        <summary>합칠 수 있는 문서</summary>
        {separate?"머리말·꼬리말과 여러 구역을 지원합니다. PNG·JPEG 그림을 지원합니다. 쪽 번호·필드는 제외하세요.":"용지와 여백이 같은 단일 구역 HWPX를 지원합니다. PNG·JPEG 그림을 지원하며 쪽 번호·머리말은 제한됩니다."}
      </details>
      <small role="status">{busy?"처리 중입니다.":missing?"목록에서 빠진 문서를 다시 첨부하세요.":skipped.length?"합칠 수 없는 파일을 제외해 주세요.":order.length<2?"서로 다른 HWPX 문서를 두 개 이상 선택하세요.":""}</small>
      <button className="primary merge-submit" disabled={busy || !!skipped.length || order.length<2 || missing} onClick={()=>void compile()}>문서 합치기</button>
    </>}
  </div>;
}
