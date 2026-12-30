import {localTime,versionLabel} from "./versionLabel";
import { useEffect, useRef, useState } from "react";
import {useLibraryPages} from "./libraryPages";
import type {Doc} from "./chatTypes";

export type VersionActions = {
  read:(path:string,method:string,body:unknown)=>Promise<unknown>;
  add:(base:Doc,file:File)=>void;
  change:(doc:Doc, action:string, others?:Doc[])=>void;
};

type Props = VersionActions & {
  doc:Doc;
  history:Doc[];
  disabled:boolean;
  allowUpload:boolean;
};

function confirmation(row:Doc,history:Doc[]){
  const latest=Math.max(row.version,...history.map(r=>r.version));
  const current=history.find(r=>r.final);
  return [latest>row.version?"최신 v"+latest+"보다 이전 버전입니다. 본문 비교에서 차이를 확인하세요.":"",
    row.sharedAuthor?"저장자 "+row.sharedAuthor:"",
    row.liveRoom?"공동편집 진행 중 · 공동 작업본은 별도입니다.":"",
    row.unresolved?"미해결 의견 "+row.unresolved+"건":"",
    current?"기존 확정 v"+current.version+"을 대체합니다.":"",
    "저장하지 않은 변경은 포함되지 않습니다. v"+row.version+"을 확정할까요?"].filter(Boolean).join("\n");
}
export function VersionTools({doc,read,history,disabled,allowUpload,add,change}:Props){
  const picker=useRef<HTMLInputElement>(null);
  const [picking,setPicking]=useState(false);
  const [selected,setSelected]=useState<Doc[]>([]);
  const [filter,setFilter]=useState("");
  const [info,describe]=useState<Doc>();
  useEffect(()=>{
    if(!doc.sharedTeam)return;
    let active=true;
    void read("/files/"+doc.id+"/versions","GET",undefined).then(data=>{
      if(active)describe((data as Doc[]).find(r=>r.id===doc.id));
    }).catch(()=>{if(active)describe(undefined);});
    return ()=>{active=false;};
  },[doc.id,doc.sharedTeam,read]);
  const row=info?.id===doc.id?info:doc;
  const older=doc.newest!==doc.id;
  const final=doc.confirmed || history.find(item=>item.final);
  const page=useLibraryPages(read,picking,doc.workspace,filter.trim(),true,0);
  const candidates=page.docs.filter(d=>d.newest!==doc.newest && d.workspace===doc.workspace);
  return <>
    <small className="version-metadata">v{row.version} · {versionLabel(row)}{row.sharedAuthor&&" · "+row.sharedAuthor}
      {row.created&&" · "+localTime(row.created*1000)}{row.reviewed&&" · 검토 완료 "+localTime(Number(row.reviewed)*1000)}</small>
    {row.liveRoom&&<small>공동편집 중에는 새 버전 업로드와 복원이 제한됩니다.</small>}
    <div className="data-actions version-tools">
      {!older && <>
        <input type="file" hidden ref={picker} aria-label="새 버전 파일" onChange={e=>{
          const file=e.target.files?.[0];
          e.target.value="";
          if(file)add(doc,file);
        }}/>
        <button disabled={disabled||!allowUpload||row.liveRoom} onClick={()=>picker.current?.click()}>새 버전 추가</button>
      </>}
      <button disabled={disabled} onClick={()=>{
        if(!doc.final && (older||final) && !confirm(confirmation(doc,history)))return;
        change(doc,doc.final?"unconfirm":"confirm");
      }}>{doc.final?"확정 해제":"확정본 지정"}</button>
      {older && <button disabled={disabled} onClick={()=>{
        if(confirm("이 내용을 최신 버전으로 다시 저장할까요? 기존 버전과 확정 표시는 유지됩니다."))change(doc,"restore");
      }}>이 버전으로 복원</button>}
      {!older && !doc.sharedTeam && <button disabled={disabled} aria-expanded={picking} onClick={()=>{
        setSelected([]);setFilter("");setPicking(!picking);
      }}>다른 문서와 묶기</button>}
      {!row.sharedAuthor && (doc.editions??history.length)>1 && <button disabled={disabled} onClick={()=>{
        if(confirm("이 버전만 별도 문서로 분리할까요?"))change(doc,"split");
      }}>따로 분리</button>}
    </div>
    {picking && <div className="version-merge">
      <p>같은 문서의 다른 버전을 선택하세요. 등록일이 가장 늦은 파일이 맨 위에 표시됩니다.</p>
      <input type="search" maxLength={256} placeholder="파일명 또는 본문 검색" aria-label="묶을 문서 검색" value={filter} onChange={e=>setFilter(e.target.value)}/>
      <div className="version-choices">
        {!candidates.length && !page.loading && !page.failed && <small>이 업무공간에 해당하는 다른 문서가 없습니다.</small>}
        {candidates.map(d=><label key={d.id}>
          <input type="checkbox" checked={selected.some(item=>item.id===d.id)}
            onChange={e=>setSelected(e.target.checked?[...selected,d]:selected.filter(item=>item.id!==d.id))}/>
          <span>{d.name} <small>{d.created && localTime(d.created*1000)}</small></span>
        </label>)}
        {(page.more||page.failed) && <button ref={page.marker} onClick={page.next}>{page.failed?"다시 시도":"문서 더 보기"}</button>}
      </div>
      <div className="data-actions">
        <button onClick={()=>setPicking(false)}>취소</button>
        <button disabled={disabled||!selected.length} onClick={()=>change(doc,"merge",selected)}>한 문서로 묶기</button>
      </div>
    </div>}
  </>;
}

export type Difference={
  memos?:{before:number;after:number;changed:boolean};
  spacing?:{lines:number;before:number;after:number}|null;
  unavailable?:boolean;
  changed:number;
  added:number;
  removed:number;
  omitted:boolean;
  partial:boolean;
  diff:{before:string;after:string}[];
};
export type Hint={id:string;other:string;token:string;otherToken:string;similar:boolean};
export function VersionHints({docs,hints,dismiss,change,disabled}:{
  docs:Doc[];hints:Hint[];dismiss:(hint:Hint)=>void;change:VersionActions["change"];disabled:boolean;
}){
  return <>{hints.map(h=>{
    const doc=docs.find(d=>d.id===h.id && d.historyToken===h.token);
    const other=docs.find(d=>d.id===h.other && d.historyToken===h.otherToken);
    if(!doc||!other)return null;
    return <div key={h.id} className="version-hint">
      <div><strong>같은 문서의 다른 버전인가요?</strong>
        <p>{doc.name} · {other.name}</p>
        <small>묶으면 기존 문서의 버전 기록에 추가됩니다. 원본은 모두 남습니다.</small>
      </div>
      <div className="data-actions">
        <button disabled={disabled} onClick={()=>dismiss(h)}>따로 두기</button>
        <button disabled={disabled} onClick={()=>change(other,"merge",[doc])}>묶기</button>
      </div>
    </div>;
  })}</>;
}

function name(d:Doc,history:Doc[]){
  const order=history.length-history.indexOf(d);
  return order+"번째 · "+d.name+(d.final?" (확정본)":"");
}

export function Comparison({history,read}:{history:Doc[]; read:VersionActions["read"]}){
  const [left,setLeft]=useState((history.slice(1).find(d=>d.final)??history[1]).id);
  const [right,setRight]=useState(history[0].id);
  const [result,setResult]=useState<Difference>();
  const [error,setError]=useState("");
  const token=history[0].historyToken;
  useEffect(()=>{
    let active=true;
    setResult(undefined);
    setError("");
    read("/files/"+right+"/versions/compare","POST",{previous:left,token})
      .then(r=>{if(active)setResult(r as Difference);})
      .catch(err=>{if(active)setError(err.message);});
    return ()=>{active=false;};
  },[left,right,read,token]);
  function choose(label:string,value:string,other:string,update:(id:string)=>void){
    return <label>{label}
      <select value={value} onChange={e=>update(e.target.value)}>
        {history.map(d=><option value={d.id} key={d.id} disabled={d.id===other}>{name(d,history)}</option>)}
      </select>
    </label>;
  }
  return <div className="version-diff">
    <div className="diff-pair">
      {choose("변경 전",left,right,setLeft)}
      {choose("변경 후",right,left,setRight)}
    </div>
    {error ? <p role="alert">{error}</p> : !result ? <p role="status">비교 중…</p> :
      <DiffSummary result={result}/>}
  </div>;
}

// Keep both originals intact. Highlight a changed span at word boundaries,
// without interpreting a number as a decision or conflating unrelated amounts.
function changedText(value:string,other:string){
  if(!value)return "—";
  if(!other)return value;
  const tokens=(text:string)=>text.split(/(\d+(?:[.,]\d+)*(?:명|건|원|개|일|월|년|회|시간|분|%)?|\s+)/u).filter(Boolean);
  const a=tokens(value), b=tokens(other);
  let start=0, end=0;
  const size=Math.min(a.length,b.length);
  while(start<size&&a[start]===b[start])start++;
  while(end<size-start&&a[a.length-1-end]===b[b.length-1-end])end++;
  return <>{a.slice(0,start).join("")}<mark><strong>{a.slice(start,a.length-end).join("")}</strong></mark>{a.slice(a.length-end).join("")}</>;
}

function differentNumbers({before,after}:Difference["diff"][number]){
  const numbers=(s:string)=>s.match(/\d+(?:[,.]\d+)*/g)?.join(" ");
  return !!before && !!after && numbers(before)!==numbers(after);
}

export function DiffSummary({result}:{result:Difference}){
  const [numbersOnly,toggle]=useState(false);
  if(result.unavailable)return <p>비교할 본문이 없습니다. 원본을 확인하세요.</p>;
  const changed=result.diff.filter(differentNumbers);
  const filter=numbersOnly&&changed.length>0;
  return <>
    <p><b>{result.diff.length ?
      "변경 "+result.changed+"줄 · 추가 "+result.added+"줄 · 삭제 "+result.removed+"줄" :
      result.partial ? "비교 가능한 본문에서 차이를 찾지 못했습니다." :
      result.spacing ? `문단 앞뒤 공백 변경 · ${result.spacing.lines}문단 · ${result.spacing.before}자 → ${result.spacing.after}자` :
      result.spacing===null ? "추출한 본문은 같지만 공백 차이는 확인하지 못했습니다." :
      "비교한 본문에 차이가 없습니다."}</b></p>
    {result.memos && <p>검토 메모 · {result.memos.before}개 → {result.memos.after}개 · {result.memos.changed?"내용 변경":result.partial?"일부만 확인":"변경 없음"}</p>}
    <small>{result.partial?"읽을 수 있는 본문 일부만 비교했습니다. ":"추출한 본문 기준입니다. "}
      그림과 서식은 원본에서 확인하세요.{result.omitted?" 긴 변경 내역은 일부만 표시합니다.":""}</small>
    {!!changed.length&&<div className="data-actions">
      <button aria-pressed={filter} onClick={()=>toggle(!filter)}>
        {filter?"전체 변경 보기":"숫자가 바뀐 부분만 보기 ("+changed.length+")"}
      </button>
    </div>}
    {(filter?changed:result.diff).map((part,i)=><div className="diff-pair" key={i}>
      <div className="diff-before"><small>{part.after?"변경 전":"삭제"}</small>{changedText(part.before,part.after)}</div>
      <div className="diff-after"><small>{part.before?"변경 후":"추가"}</small>{changedText(part.after,part.before)}</div>
    </div>)}
  </>;
}

export function EditorHistory({source,read,locked,changed}:{
  source:string;read:VersionActions["read"];locked:boolean;
  changed:(rows:Doc[],restored?:Doc)=>void;
}){
  const [rows,setRows]=useState<Doc[]>([]);
  const [error,setError]=useState("");
  const [saving,setSaving]=useState(false);
  const [compare,setCompare]=useState(false);
  const path="/files/"+source+"/versions";
  useEffect(()=>{
    let active=true;
    read(path,"GET",undefined).then(data=>{if(active)setRows(data as Doc[]);})
      .catch(err=>{if(active)setError(err.message);});
    return ()=>{active=false;};
  },[path,read]);
  async function change(row:Doc,action:"confirm"|"unconfirm"|"restore"){
    if(saving||locked)return;
    if(action==="restore"&&!confirm("이 내용을 새 버전으로 복원할까요? 기존 버전과 확정 표시는 유지됩니다."))return;
    if(action==="confirm"&&(row.id!==rows[0]?.id||rows.some(r=>r.final))&&!confirm(confirmation(row,rows)))return;
    setSaving(true);
    setError("");
    let committed=false;
    try{
      const result=await read("/files/"+row.id+"/versions","POST",{action,token:row.historyToken,others:{}}) as {id:string};
      committed=true;
      const data=await read(path,"GET",undefined) as Doc[];
      setRows(data);
      changed(data,action==="restore"?data.find(d=>d.id===result.id):undefined);
    }catch(err){
      if(committed)setRows([]);
      setError(committed?"변경은 저장되었습니다. 버전 기록을 다시 여세요.":(err as Error).message);
    }finally{setSaving(false);}
  }
  return <div className="panel-body editor-history">
    <small>자동 저장한 임시본은 정식 버전 기록에 포함되지 않습니다.</small>
    {error&&<p role="alert">{error}</p>}
    {!rows.length&&!error&&<p>버전 기록을 불러오는 중…</p>}
    {locked&&<small>편집 중인 내용을 저장한 뒤 버전을 변경할 수 있습니다.</small>}
    {rows.length>1&&<button className="secondary" aria-expanded={compare} onClick={()=>setCompare(!compare)}>본문 비교</button>}
    {compare&&rows.length>1&&<Comparison key={rows[0].historyToken} history={rows} read={read}/>}
    {rows.map((row,i)=><section key={row.id}>
      <b>v{row.version}{i===0?" · 최신본":""}{row.final?" · 확정본":""}{row.id===source?" · 열려 있음":""}</b>
      <div>{row.name}</div>
      <small>{row.created&&localTime(row.created*1000)} · {versionLabel(row)}{row.sharedAuthor&&" · "+row.sharedAuthor}{row.reviewed&&" · 검토 완료 "+localTime(Number(row.reviewed)*1000)}</small>
      <div className="data-actions">
        <button disabled={saving||locked} onClick={()=>void change(row,row.final?"unconfirm":"confirm")}>{row.final?"확정 해제":"확정본 지정"}</button>
        {i>0&&<button disabled={saving||locked} onClick={()=>void change(row,"restore")}>이 버전으로 복원</button>}
      </div>
    </section>)}
  </div>;
}
