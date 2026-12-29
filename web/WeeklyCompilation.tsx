import {useEffect, useRef, useState} from "react";
import type {HostAccess} from "./onedit";
import {explain, hostApi} from "./onedit";
import type {WritingChoice, WritingFiles} from "./WritingSkills";
import {compilation,type NativePlugin} from "./nativePlugin";
import {Icon} from "./ui";

export type Review = {
  pages:number; files:{start:number;pages:number;body:string[];issues:string[];
    before?:{mark:string;pt:number;standard:number}[]}[];
  difference?:{page:number;mergedPage:number;shiftY?:number};error?:string;failed?:number|null;sha256?:string;hwpx?:string;
};
const signals:Record<string,string>={
  pages:"한 쪽 초과", body:"본문 15pt·줄간격 160%와 다름", lines:"두 줄을 넘는 본문 항목",
  outline:"□·○ 본문 서식 확인 필요", style:"기호별 글꼴·정렬·문단 간격 차이",
  sequence:"○ 또는 - 4개 이상 연속",
};
const reasons:Record<string,string>={
  media:"그림 등 내장 자료가 포함되어 있습니다.",
  page_number:"쪽 번호를 포함한 제출본입니다.",
  cover:"요약이 한 쪽에 들어가지 않습니다. 부서별 원문은 그대로 두고 요약만 줄인 뒤 다시 취합하세요.",
  open:"한 구역의 열 수 있는 HWPX인지 확인하세요.",
  structure:"일부 구성 요소를 그대로 옮길 수 없습니다. 그림·쪽 번호·머리말·필드 등이 없는 단일 구역 본문과 일반 표를 사용하세요.",
  paper:"첫 제출본과 용지 또는 여백이 다릅니다. 원본의 쪽 설정을 확인하세요.",
  export:"취합한 파일을 다시 열 수 없습니다. 문서의 크기와 서식을 확인하세요.",
  pagination:"다시 열었을 때 쪽 수나 문단 수가 달라졌습니다.",
  spacing:"다시 열었을 때 문단 위아래 간격이나 줄간격이 원본과 달라졌습니다.",
  render:"다시 열었을 때 이 제출본의 조판이 달라졌습니다.",
};
const ext = (name:string)=>/\.hwpx$/i.test(name);

type Part = {id:string;version:number;name?:string};

export async function weeklyBundle(auth:HostAccess, workspace:string, files:Part[], cover?:Part & {turn:string}) {
  const {hwpx,...report}=await hostApi<Review>(auth,"weekly-compile",{files:files.map(({id,version})=>({id,version})),workspace,cover});
  if (report.error) {
    const n=report.failed;
    const where=n==null ? "" : cover && n===0 ? "첫 쪽 요약 · " : (n+(cover?0:1))+"번째 제출본 · ";
    const part=n==null ? undefined : files[n-(cover?1:0)];
    const diff=report.difference;
    const shift=diff?.shiftY;
    const note=diff ? "원본 "+diff.page+"쪽과 취합본 "+diff.mergedPage+"쪽의 "+
      (shift ? "첫 글자 위치가 "+Math.abs(shift)+"px "+(shift<0?"위":"아래")+"로 달라졌습니다." : "배치가 다릅니다.") :
      reasons[report.error] || "원문 대조에 실패했습니다.";
    const next=["render","spacing","pagination"].includes(report.error)
      ? " 제목과 첫 문단 간격을 확인하거나 해당 제출본을 목록에서 제외한 뒤 다시 시도하세요." : "";
    throw Error(where+(part?(part.name ? part.name+" · ":"")+"v"+part.version+" · ":"")+note+" 취합본을 만들지 않았습니다."+next);
  }
  if (!hwpx || !report.sha256 || report.files.length!==files.length+(cover?1:0) ||
      (cover && report.files[0].pages!==1)) throw Error("editor_weekly_integrity");
  const bytes=Uint8Array.from(atob(hwpx),c=>c.charCodeAt(0));
  const digest=await crypto.subtle.digest("SHA-256",bytes);
  if (Array.from(new Uint8Array(digest),n=>n.toString(16).padStart(2,"0")).join("")!==report.sha256)
    throw Error("editor_weekly_integrity");
  const file=new File([bytes],cover?"주간업무보고_요약포함.hwpx":"주간업무보고_취합.hwpx",{type:"application/hwp+zip"});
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
  const missing=order.some(id=>!originals.has(id));
  const restricted=order.some(id=>!originals.get(id)?.approved && !originals.get(id)?.pending);
  const partial=order.some(id=>originals.get(id)?.status!=="extracted");
  const names=order.map(id=>originals.get(id)?.name.normalize("NFC"));
  const duplicates=names.some((name,i)=>name && names.indexOf(name)!==i);
  const warnings=review?.files.filter(r=>r.issues.length).length || 0;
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
      setProgress("자료 등록 중 · "+(i+1)+"/"+batch.length);
      try {
        const id=await files.keep(file);
        if (!ids.includes(id)) ids.push(id);
        else failures.push(file.name+" · 이미 추가한 제출본입니다.");
      } catch(err){failures.push(file.name+" · "+explain(err));}
    }
    change(ids); notice(previous=>[...previous,...failures]); setProgress("");
  };
  async function compile(){
    if (duplicates && !window.confirm("같은 이름의 제출본이 있습니다. 판본과 순서를 확인했나요? 모두 포함해 취합합니다.")) return;
    change(order); setProgress("원문과 취합본의 쪽별 조판 대조 중…");
    try {
      const items=order.map(id=>({id,version:originals.get(id)!.version,name:originals.get(id)!.name}));
      const {report,file}=await weeklyBundle(auth,files.workspace,items);
      setReview(report);setOutput(file);
    } catch(err){setError(explain(err));}
    finally {setProgress("");}
  }
  async function keep(file:File){
    setProgress("취합본 저장 중…");setError("");
    try {
      const id=await files.keep(file);
      if (alive.current) open(id,file.name);
    } catch(err){setError(explain(err));}
    finally {setProgress("");}
  }
  return <div className="weekly-compile">
    <p>부서별 HWPX 제출본을 2개 이상 선택하세요. 그림·쪽 번호·머리말이 있으면 취합이 제한될 수 있습니다. 첫 파일을 기준으로 서식과 쪽 수를 확인하고, 원문을 순서대로 합칩니다.</p>
    <div className="writing-files">
      <input ref={picker} type="file" hidden multiple accept=".hwpx" onChange={e=>{
        const items=Array.from(e.target.files||[]);e.target.value="";
        if(items.length)void add(items);
      }}/>
      <button className="secondary" disabled={busy} onClick={()=>picker.current?.click()}><Icon name="clip" size={16}/>HWPX 여러 개 추가</button>
      <label>업무공간에서 추가
        <select disabled={busy} value="" onChange={e=>{if(e.target.value)change([...order,e.target.value]);}}>
          <option value="">제출본 선택</option>
          {files.originals.filter(f=>!order.includes(f.id)).map(f=><option key={f.id} value={f.id}>{f.name} · v{f.version}</option>)}
        </select>
      </label>
    </div>
    <p className="writing-aside">원본은 업무공간에 저장됩니다. 취합은 원문 그대로 진행합니다. 요약이나 표 정리 요청을 채팅에 전송할 때만 모델이 자료를 읽습니다.</p>
    {order.length>0 && <h4>취합 순서 · {order.length}개</h4>}
    {duplicates && <p role="alert">같은 이름의 제출본이 있습니다. 중복 취합을 피하려면 판본을 확인해 제외하세요.</p>}
    <ol className="weekly-list" aria-label="취합 순서">
      {order.map((id,i)=>{
        const f=originals.get(id), r=review?.files[i],name=f?.name || files.files.find(x=>x.id===id)?.name || "사용할 수 없는 원본";
        return <li key={id}>
          <div><b>{i+1}. {name}</b>
            <small>{f?"v"+f.version:"제출본을 다시 선택하세요"}{!i?" · 서식 기준":""}
              {r && " · "+r.start+(r.pages>1?"–"+(r.start+r.pages-1):"")+"쪽"}
              {r?.body.length ? " · "+r.body.join(", "):""}</small>
            {r?.issues.map(k=>k==="before" ? <small className="weekly-note weekly-before" key={k}>
              문단 위 간격 좁음 · 최소 / 기본
              <span>{r.before?.map(v=><span key={v.mark}>{v.mark} {v.pt}pt / {v.standard}pt</span>)}</span>
            </small> : <small className="weekly-note" key={k}>{signals[k] || k}</small>)}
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
      <div className="writing-need" role="status">
        <b>{review.pages}쪽 · 원문과 쪽별 조판 일치</b>
        {warnings ? warnings+"개 파일에서 확인할 항목이 있습니다. 쪽 수와 서식을 원본대로 유지했습니다." : "첫 파일 기준 서식과 부서별 한 쪽 확인"}
      </div>
      {summaryError&&<p role="alert">{summaryError}</p>}
      <div className="weekly-actions" ref={actions}>
        <button className="primary" disabled={busy || !method || partial} onClick={()=>{
          if (!method || !files.prepareSummary(order)) return;
          pick({spec:{key:method.id,sha256:method.version},title:"파일 합치기 · 첫 쪽 요약",weekly:true,
            files:order,hint:order.length+"개 제출본에서 전체 요약 한 쪽만 작성합니다. 원문은 그대로 뒤에 붙입니다."});
        }}>첫 쪽 요약 추가</button>
        <button className="secondary" disabled={busy} onClick={()=>download(output,output.name)}>취합본 받기</button>
        <button className="secondary" disabled={busy} onClick={()=>void keep(output)}>업무공간에 저장하고 열기</button>
      </div>
      <p className="writing-aside">{partial ? "일부만 추출된 제출본이 있어 원문 취합만 가능합니다." :
        "요약을 선택하고 채팅에서 전송하면 선택한 모델이 첫 장을 작성합니다. 취합본 받기와 업무공간 저장은 원본만 포함합니다."}</p>
    </> : <>
      <button className="primary" disabled={busy || !!skipped.length || order.length<2 || missing} onClick={()=>void compile()}>서식·쪽 확인 및 취합</button>
      <p className="writing-aside">글꼴·문단 간격·줄간격과 용지를 확인합니다. 한 쪽을 넘어도 원문과 서식을 그대로 유지합니다.</p>
    </>}
  </div>;
}
