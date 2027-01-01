import {FieldReview} from "./FieldReview";
import type {LayoutMap} from "../../web/layoutProposal";
import {FieldControl,LabIcon} from "./LabControls";
import {decide} from "./decide";
import {parse,serialize} from "./entry";
import {useEffect,useRef,useState} from "react";
import type {Inputs} from "./entry";
import type {Packet,LocalForms} from "./browser/client";
import {host} from "./member";

type Row={index:number;value:string;quote:string;lines?:number[]};
const messages:Record<string,string>={
  busy:"앞선 요청을 처리하고 있습니다. 잠시 뒤 다시 시도하세요.",
  rate:"요청이 많습니다. 1분 뒤 다시 시도하세요.",
  quota:"AI 이용 한도를 모두 사용했습니다. 직접 입력은 가능합니다.",
  unavailable:"현재 AI 작성이 연결되어 있지 않습니다.",
  input:"항목 수와 글자 수를 확인하세요.",
  editor_shared_form_private:"전송할 내용에 연락처 등이 있습니다. 개인정보를 지우고 다시 시도하세요."
};

type Evidence={label:string;text:string;shortened?:boolean};
type Basis={label:string;quote:string;value:string;lines?:number[];source?:string};
type Props={mapping?:LayoutMap;changeMapping?:(next:LayoutMap,tableValues?:Inputs)=>void;packet?:Packet;rescope:(bounds:number[])=>void;local:LocalForms;url:string;names:string[];files:File[];values:Inputs;apply:(values:Inputs)=>void;
  editing:boolean;correct?:(()=>void);locked:(busy:boolean)=>void;notes:string[];unmapped:boolean};
const empty=():Inputs=>Object.create(null);

async function extract(file:File,local:LocalForms):Promise<Evidence>{
  if(!file.size||file.size>10*1024**2)throw Error();
  if(/\.hwpx$/i.test(file.name)){
    const result=await local.reference(file);
    return {label:file.name,text:result.text,shortened:result.truncated};
  }
  if(!/\.(txt|md|csv)$/i.test(file.name))throw Error();
  const text=new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer());
  if(!text.trim()||text.includes("\0"))throw Error();
  return {label:file.name,text:text.slice(0,120000),shortened:text.length>120000};
}

function evidenceLines(refs:Evidence[]){
  return refs.filter(x=>x.text.trim()).flatMap(doc=>[...doc.text.trim().split("\n").map((text,i)=>({
    label:doc.label+" · 추출문 "+(i+1)+"행",text:text.trim()
  })),undefined]);
}

function trace(refs:Evidence[],source:string,r:Row):Basis|undefined{
  const docs=refs.filter(x=>x.text.trim());
  if(!docs.length)return {label:"작성 요청 기준",quote:"",value:r.value};
  const lines=evidenceLines(refs);
  // Keep a snapshot of the actual draft input even if the user changes references later.
  const parts=r.lines?.map(n=>lines[n-1]);
  if(!parts?.length){
    const doc=docs.find(d=>r.quote&&d.text.includes(r.quote));
    if(!doc)return;
    return {label:doc.label,quote:r.quote,value:r.value};
  }
  if(parts.some(line=>!line?.text))return;
  return {source,lines:r.lines,label:"작성 당시 근거 "+parts.length+"곳",
    quote:parts.map(p=>p!.label+"　"+p!.text).join("\n"),value:r.value};
}

export function Draft({mapping,changeMapping,packet,rescope,local,url,names,files,values,apply,editing,correct,locked,notes,unmapped}:Props){
  const [guide,direct]=useState(packet?.guide??"");
  const [mode,choose]=useState(names.some(n=>/본문|사업개요|추진|성과|계획|개선|사업내용|배경/.test(n))?"report":"grid");
  const [start,from]=useState(packet?.start??0),[stop,to]=useState(packet?.stop??0);
  const [task,write]=useState(""),[refs,setRefs]=useState<Evidence[]>([]);
  const [error,fail]=useState(""),[busy,wait]=useState("");
  const [basis,cite]=useState<Record<string,Basis>>(()=>Object.create(null));
  const [before,save]=useState<{values:Inputs;basis:Record<string,Basis>}>();
  const [target,setTarget]=useState(""),[preview,compare]=useState<Basis>();
  const [open,compose]=useState(false),[skip,exclude]=useState<string[]>([]);
  const [manuscript,setManuscript]=useState("");
  const [paste,pasting]=useState(false),[copy,status]=useState("");
  const controller=useRef<AbortController>(null);
  const panel=useRef<HTMLDivElement>(null);
  const started=useRef(false);
  useEffect(()=>()=>{
    controller.current?.abort();
  },[]);
  useEffect(()=>{
    if(!started.current&&files.length){started.current=true;void read(files);}
  },[]);
  useEffect(()=>{if(editing){setTarget("");compare(undefined);}},[editing]);
  const missing=names.filter(k=>!values[k]?.trim());
  const fields=target?[target]:missing.filter(k=>!skip.includes(k));
  const source=refs.map(x=>x.text.trim()).filter(Boolean).join("\n\n");
  const cited=new Set(names.flatMap(k=>basis[k]?.source===source&&basis[k].value===values[k]?basis[k].lines??[]:[]));
  const uncited=!open&&cited.size?evidenceLines(refs).filter((line,i)=>line?.text&&!cited.has(i+1)):[];
  const overflow=fields.length>32||fields.join("").length>800;
  const candidates=target?[target]:missing;
  function reset(){fail("");compare(undefined);}
  function progress(note:string){wait(note);locked(!!note);}
  function top(){panel.current?.closest(".form-scroll")?.scrollTo(0,0);}
  function change(key:string,value:string){
    const next=Object.assign(empty(),values,{[key]:value});
    apply(next);
  }
  function commit(updates:Inputs,origins:Record<string,Basis>){
    save({values,basis});
    apply(Object.assign(empty(),values,updates));
    cite(Object.assign(Object.create(null),basis,origins));
    compose(false);setTarget("");reset();top();
  }
  async function read(batch:File[]){
    progress("이 PC에서 참고자료를 읽고 있습니다.");reset();
    const docs:Evidence[]=[],failed:string[]=[];
    try{
      let size=refs.reduce((n,r)=>n+r.text.length,0);
      for(const file of batch){
        try{
          if(size>=240000)throw Error();
          const doc=await extract(file,local);
          size+=doc.text.length;
          if(size>240000)throw Error();
          docs.push(doc);
        }catch{failed.push(file.name);}
      }
      setRefs(old=>[...old,...docs]);
      if(failed.length)fail("읽지 못한 파일 · "+failed.join(", ")+" — 파일당 10MB, 추출 합계 24만 자 이내의 HWPX 또는 UTF-8 TXT·MD·CSV를 사용하세요.");
    }finally{progress("");}
  }
  function insert(){
    const parsed=parse(manuscript,names);
    const updates=empty(),origins:Record<string,Basis>=Object.create(null);
    for(const name of fields){
      const value=parsed[name];
      if(!value?.trim())continue;
      updates[name]=value;origins[name]={label:"직접 넣은 원고",quote:"",value};
    }
    if(!Object.keys(updates).length){fail("연결된 항목명과 원고의 항목명이 같은지 확인하세요.");return;}
    commit(updates,origins);
  }
  async function draft(){
    if(!host.model){fail("이 경로는 AI 작성이 허용되지 않습니다. 직접 입력하세요.");return;}
    if(!await decide("선택한 근거와 요청을 "+host.model+" 모델로 전송할까요?","항목과 작성방법이 함께 전송됩니다. 개인정보나 비공개 정보가 포함되었는지 확인하세요.","전송하고 작성"))return;
    reset();
    progress(mode==="report"?"AI가 보고서 지침에 따라 집필하고 편집합니다.":"AI가 근거를 확인하고 표를 채웁니다.");
    const job=new AbortController();controller.current=job;
    try{
      const response=await host.api(url,{method:"POST",signal:job.signal,
        headers:{"Content-Type":"application/json","X-Form-Lab":"1"},
        body:JSON.stringify({...(host.invitation?{invitation:host.invitation}:{}),fields,request:task,source,guide,mode,consent:true})});
      const data=await response.json();
      if(!response.ok){fail(messages[data.detail]||"초안을 만들지 못했습니다. 잠시 뒤 다시 시도하세요.");return;}
      const updates=empty(),origins:Record<string,Basis>=Object.create(null);
      for(const r of data.fields as Row[]){
        const key=fields[r.index],proof=trace(refs,source,r);
        if(!key||!proof)continue;
        updates[key]=r.value;origins[key]=proof;
      }
      if(!Object.keys(updates).length){fail("자료에서 채울 수 있는 항목을 찾지 못했습니다. 요청이나 근거를 보완하거나 아래에서 직접 입력하세요.");return;}
      if(target&&values[target]?.trim())compare(origins[target]);
      else commit(updates,origins);
    }catch{if(!job.signal.aborted)fail("AI 연결이 끊어졌습니다. 기존 입력은 유지됩니다.");}
    finally{progress("");controller.current=null;}
  }
  const orphan=Object.keys(values).filter(k=>!names.includes(k)&&values[k]?.trim());
  return <div className="reply" ref={panel}>
    <div className="bar"><strong>직접 입력</strong>
      <small>{names.length-missing.length} / {names.length}개 작성</small></div>
    {packet?.failed&&<p className="warn">제출 영역 분리를 확인하지 못했습니다. 전체 원본에서 위치와 포함 내용을 확인하세요.</p>}
    {correct&&packet?.blocks&&<details className="send-list">
      <summary>{packet.whole?"전체 문서":"제출용 문서"} · {packet.start+1}~{packet.stop}번 블록 · 범위 확인</summary>
      <small>표와 문단을 원본 순서로 표시합니다. 예시와 참고자료는 자동 전송하지 않습니다.</small>
      <ol className="packet-blocks">{packet.blocks.map((b,i)=><li key={i}>
        <b>{i>=packet.start&&i<packet.stop?"작성":b.kind}</b> {b.label}</li>)}</ol>
      <div className="actions">
        <label>시작<input type="number" min={1} max={stop} value={start+1} onChange={e=>from(Number(e.target.value)-1)}/></label>
        <label>끝<input type="number" min={start+1} max={packet.blocks.length} value={stop} onChange={e=>to(Number(e.target.value))}/></label>
        <button className="secondary" disabled={!!busy||start<0||start>=stop||stop>packet.blocks.length||!Number.isInteger(start+stop)} onClick={()=>rescope([start,stop])}>범위 변경</button>
      </div>
    </details>}
    {unmapped&&correct&&<p className="warn">작성 위치를 판단하기 어렵습니다. 우선 답변 원고를 만든 뒤 ‘위치 수정’에서 연결하세요.</p>}
    <div className="actions revise-actions">
      <button className="ai-drawer" disabled={!!busy} aria-expanded={open} onClick={()=>{compose(!open);setTarget("");reset();}}><LabIcon name="spark"/> AI로 초안 채우기{refs.length?" · 근거 "+refs.length+"건":""}<LabIcon name="down" size={16}/></button>
      {before&&<button className="secondary" onClick={async()=>{
        if(!await decide("마지막 초안을 적용하기 전으로 돌아갈까요? 이후 직접 수정한 값도 바뀝니다."))return;
        apply(before.values);cite(before.basis);save(undefined);compose(true);
      }}>적용 취소</button>}</div>
    {open&&<section className="reply-compose">
      {target&&<div className="bar"><b>{target}만 다시 작성</b><button className="secondary" disabled={!!busy}
        onClick={()=>{setTarget("");compose(false);reset();}}>돌아가기</button></div>}
      {!target&&<div className="actions modes">{["AI 초안","완성 원고 넣기"].map((s,i)=>
        <button key={s} disabled={!!busy} aria-pressed={paste===!!i} onClick={()=>{pasting(!!i);reset();}}>{s}</button>)}</div>}
      <label>{paste?"완성 원고":"작성 요청 · 메일 내용"}
        <textarea disabled={!!busy} aria-label="작성 요청" rows={paste?7:3} value={paste?manuscript:task}
          placeholder={paste?"항목명: 내용 형식 또는 ## 제목 다음에 본문을 붙여넣으세요.":"예) 붙임 자료에서 올해 실적과 향후 계획을 정리해 주세요."}
          onChange={e=>{(paste?setManuscript:write)(e.target.value);reset();}}/></label>
      {!paste&&<>
        <label>작성 방식
          <select aria-label="작성 방식" disabled={!!busy} value={mode} onChange={e=>choose(e.target.value)}>
            <option value="report">보고서형 (문장 다듬기)</option><option value="grid">양식형 (항목 그대로 채우기)</option>
          </select>
        </label>
        {(packet||guide)&&<label>작성방법 · AI에 보낼 조건
          <textarea aria-label="작성방법" rows={3} disabled={!!busy} value={guide} onChange={e=>direct(e.target.value)}/>
          <small>제출 기준만 남기세요. 예시와 숫자를 실제 근거로 사용하지 않습니다.</small>
        </label>}
        {guide.length>3000&&<p className="warn">작성방법을 3,000자 이내로 줄여 주세요.</p>}
        {packet?.reference&&<details className="send-list">
          <summary>원본 참고자료 · 전송 제외</summary>
          <p style={{whiteSpace:"pre-wrap",maxHeight:"10rem",overflow:"auto"}}>{packet.reference}</p>
          <button className="secondary" disabled={!!busy||refs.some(r=>r.label==="서식 내 참고자료")}
            onClick={()=>setRefs([...refs,{label:"서식 내 참고자료",text:packet.reference}])}>근거로 추가 후 검토</button>
          <small>앞 12,000자까지 표시합니다. 실제 근거만 남겨 주세요.</small>
        </details>}
        <div className="actions refs">
          <label className="secondary file-add">＋ 근거자료 추가<input aria-label="근거자료 추가" type="file" multiple
            disabled={!!busy} accept=".hwpx,.txt,.md,.csv" onChange={e=>{if(e.target.files?.length)void read(Array.from(e.target.files));e.target.value="";}}/></label>
          <button className="secondary" disabled={!!busy} onClick={()=>{reset();setRefs([...refs,{label:"붙여넣은 자료",text:""}]);}}>글자 붙여넣기</button>
        </div>
        {refs.map((r,i)=><div key={i} className="reference">
          <div className="bar"><b>{r.label}</b>
            <button disabled={!!busy} onClick={()=>{reset();setRefs(refs.filter(x=>x!==r));}}>제외</button></div>
          {r.shortened&&<small>앞부분 12만 자까지 불러왔습니다.</small>}
          <textarea rows={4} aria-label={"근거 "+(i+1)} disabled={!!busy} value={r.text}
            onChange={e=>{reset();setRefs(refs.map(x=>x===r?{...x,text:e.target.value}:x));}}/>
        </div>)}
        {refs.length>0&&<small>전송할 근거 {source.length.toLocaleString()} / 12,000자 · 필요한 부분만 남기세요.</small>}
        <details open={overflow||undefined} className="send-list">
          <summary>작성할 항목 {fields.length}개 · 선택 변경</summary>
          <div>{candidates.map(k=><label key={k}><input type="checkbox" disabled={!!busy||!!target}
            checked={fields.includes(k)} onChange={()=>exclude(skip.includes(k)?skip.filter(n=>n!==k):[...skip,k])}/>{k}</label>)}</div>
        </details>
        {overflow&&<p className="warn">한 번에 최대 32개, 항목명 합계 800자까지 선택하세요.</p>}
        {source.length>12000&&<p className="warn">근거를 12,000자 이내로 줄여 주세요.</p>}
        {task.length>2000&&<p className="warn">작성 요청을 2,000자 이내로 줄여 주세요.</p>}
        {!source&&!task.trim()&&!busy&&<small>근거자료가 없으면 작성 요청에 확인한 사실을 적어 주세요. 원본의 예시 값은 근거로 쓰지 않습니다.</small>}
        <small>선택한 항목명, 작성방법, 요청과 위 근거 글자만 선택한 모델({host.model==="luna"?"GPT-6 Luna":host.model==="solar"?"Solar Mini 4.5":host.model})로 보냅니다. 개인정보와 비공개 내용은 지워 주세요.</small>
        <button className="secondary generate" onClick={draft} disabled={!!busy||guide.length>3000||!fields.length||overflow||source.length>12000||task.length>2000||!(task.trim()||source)}>
          {target?"이 항목만 다시 작성":"AI로 초안 작성"}</button>
        {!target&&!fields.length&&<small>입력한 값은 보호됩니다. 아래에서 개별 항목을 다시 작성할 수 있습니다.</small>}
      </>}
      {paste&&<button className="secondary generate" disabled={!!busy||!manuscript.trim()||!fields.length} onClick={insert}>AI 호출 없이 빈칸 채우기</button>}
      {busy&&<p role="status">{busy} {controller.current&&<button className="secondary" onClick={()=>controller.current?.abort()}>응답 대기 중단</button>}</p>}
      {error&&<p role="alert" className="warn">{error}</p>}
      {preview&&<div className="revision">
        <b>기존 값</b><p>{values[target]}</p>
        <b>새 제안</b><p>{preview.value}</p><small>{preview.label}&#12288;{preview.quote}</small>
        <button className="secondary" onClick={()=>commit({[target]:preview.value},{[target]:preview})}>이 값으로 교체</button>
      </div>}
    </section>}
    {!open&&!!error&&<p className="warn" role="alert">{error}</p>}
    {!!missing.length&&missing.length<names.length&&<div className="missing-fields"><small>확인 필요 {missing.length}개</small>
      {missing.map(k=><button key={k} onClick={()=>panel.current?.querySelectorAll<HTMLElement>(".field :is(input,textarea)")[names.indexOf(k)]?.focus()}>{k}</button>)}</div>}
    {!!uncited.length&&<details className="unquoted">
      <summary>초안에 인용되지 않은 근거 {uncited.length}행</summary>
      <small>제외 조건이나 수치가 빠졌는지 확인하세요. 인용되지 않은 행도 요약에 포함됐을 수 있습니다.</small>
      {uncited.map((line,i)=><p key={i}><b>{line!.label}</b><br/>{line!.text}</p>)}
    </details>}
    {notes.length>0&&<details className="field-caution"><summary>서식 확인 사항 {notes.length}건</summary>{notes.map((n,i)=><p key={i}>{n}</p>)}</details>}
    <div className="bar correct"><b>작성할 항목</b>
      {correct&&<button className="secondary" disabled={!!busy} onClick={correct}>위치 수정</button>}</div>
    {correct&&mapping&&!editing&&Object.values(mapping.slots).includes("비우기")&&
      <small>‘비우기’로 지정된 원문은 사본에서 빠집니다. 필요한 소제목이나 안내문은 ‘위치 수정’에서 그대로 두세요.</small>}
    {mapping&&!editing&&<FieldReview map={mapping} local={local} values={values} update={v=>change("전체",v)}
      disabled={!!busy} remap={changeMapping}/>}
    {names.map(k=>{
      const proof=basis[k],match=proof&&proof.value===values[k];
      return <section className="answer-item" key={k}>
        <div className="bar"><b>{k}</b>{values[k]?.trim()&&<button disabled={!!busy} onClick={()=>{reset();setTarget(k);pasting(false);compose(true);top();}}>다시 작성</button>}</div>
        <label className="field"><FieldControl name={k} busy={!!busy} value={values[k]??""}
          change={text=>{change(k,text);if(target===k)compare(undefined);}}/></label>
        {match?(proof.quote?<details className="proof"><summary>{proof.label} · 원문 보기</summary><q>{proof.quote}</q></details>:
          <small>{proof.label}</small>):
          values[k]&&<small>직접 입력{proof?" · 수정한 내용은 근거를 다시 확인하세요.":""}</small>}
      </section>;
    })}
    {orphan.map(k=><div className="warn" key={k}>위치가 해제된 원고 · {k}<p>{values[k]}</p></div>)}
    <button className="secondary" disabled={missing.length===names.length} onClick={async()=>{
      try{await navigator.clipboard.writeText(serialize(values,names));status("원고를 복사했습니다.");}
      catch{status("브라우저에서 복사를 허용해 주세요.");}
    }}>답변 원고 복사</button> <small>{copy}</small>
  </div>;
}
