import {useEffect,useRef,useState} from "react";
import {request} from "./Teams";
import type {Props,Board,Target} from "./Collections";
import {applied,edition} from "./CollectionMail";
import {Issues,type Issue} from "./CollectionIssues";
import "./collectionBatch.css";

type Kind="zip"|"hwpx";
type Part={kind:Kind;groups:string[][];ids:string};
type Input=Pick<Props,"client"|"formAgent"|"download">&{board:Board;busy:boolean;lock:(v:boolean)=>void;
  visible:Target[];clone:()=>void;inspect:(target:Target)=>void};
type Result={stamp:string;findings:Record<string,Issue[]>};
const last=(t:Target)=>t.history.find(v=>v.id===t.review)??applied(t);

export function CollectionBatch({client,board,visible,clone,inspect,formAgent,download,busy,lock}:Input){
  const [pick,choose]=useState<Set<string>>();
  const [message,note]=useState("");
  const [error,fail]=useState("");
  const [part,offer]=useState<Part>();
  const [result,report]=useState<Result>();
  const [running,start]=useState(false);
  const stopped=useRef(false);
  const [search,query]=useState("");
  const endpoint="/forms/collection/"+board.id;
  const editions=board.targets.flatMap(target=>{
    const item=applied(target);
    return item?[{name:target.name,target,item}]:[];
  });
  const checks=board.targets.flatMap(target=>{
    const item=last(target);
    return item?[{target,item}]:[];
  });
  const originals=editions.map(r=>r.item.source);
  const stamp=JSON.stringify([board.id,checks.map(r=>r.item.source),originals]);
  const current=useRef(stamp);
  current.current=stamp;
  useEffect(()=>()=>{stopped.current=true;},[]);
  const selected=editions.filter(r=>pick?pick.has(r.item.source):editions.length<=8);
  const sources=selected.map(r=>r.item.source);
  const ids=JSON.stringify([stamp,sources]);
  const fallback=board.compilation?.status==="failed";
  const matched=new Set(visible.map(t=>t.id));
  const filtered=editions.filter(r=>matched.has(r.target.id)&&r.name.toLowerCase().includes(search.trim().toLowerCase()));
  function change(keys:string[]){
    choose(new Set(keys));offer(undefined);fail("");note("");
  }
  async function run(action:()=>Promise<void>){
    if(busy||running)return;
    stopped.current=false;start(true);lock(true);fail("");note("");
    try{await action();}
    catch(e){fail((e as Error).message||"작업을 완료하지 못했습니다. 최신 현황을 확인하세요.");}
    finally{start(false);lock(false);}
  }
  function check(){
    if(stopped.current)throw Error("작업을 중단했습니다. 원본과 제출 상태는 유지됩니다.");
    if(current.current!==stamp)throw Error("도중에 제출본이 변경됐습니다. 최신 판본으로 다시 실행하세요.");
  }
  async function audit(){
    report(undefined);
    const findings:Record<string,Issue[]>={};
    for(let i=0;i<checks.length;i+=10){
      check();
      note("필수 항목과 수치 확인 중 · "+i+"/"+checks.length);
      Object.assign(findings,await request(client,endpoint+"/recheck","POST",{sources:checks.slice(i,i+10).map(x=>x.item.source)}));
    }
    check();report({stamp,findings});note("");
  }
  async function save(kind:Kind,keys:string[],suffix=""){
    check();
    const value=await request(client,endpoint+"/download","POST",{kind,sources:keys});
    check();
    download(value,board.title+(kind==="zip"?"_선택 원본":"_선택 합본")+suffix+"."+kind);
    note(keys.length+"건 · 다운로드를 시작했습니다.");
  }
  async function prepare(kind:Kind,keys=sources){
    offer(undefined);
    const groups:string[][]=await request(client,endpoint+"/partition","POST",{kind,sources:keys});
    check();
    if(groups.length===1)return save(kind,groups[0]);
    offer({kind,groups,ids});
  }
  async function rewrite(){
    const verify=()=>request(client,endpoint+"/partition","POST",{kind:"references",sources});
    try{await verify();}catch{throw Error("판본과 용량을 확인하세요. 근거는 파일당 10MiB, 합계 30MiB 이내로 선택하세요.");}
    const p=await request(client,endpoint);
    const file=new File([p.portable?p.file:Uint8Array.from(atob(p.file),c=>c.charCodeAt(0))],board.title+(p.portable?".galpi":".hwpx"));
    const refs:File[]=[];
    for(const {name,item} of selected){
      check();
      note("근거 준비 중 · "+refs.length+"/"+selected.length);
      const blob=await request(client,"/collections/"+board.id+"/files/"+item.source+"/download");
      refs.push(new File([blob],name+" v"+item.number+".hwpx"));
    }
    check();await verify();check();
    note("");formAgent?.(file,refs);
  }
  const issues=result?.stamp===stamp?checks.filter(r=>result.findings[r.item.source]?.length):undefined;
  const disabled=busy||running;
  return <section className="batch-panel" aria-label="취합 업무 관리">
    <div className="batch-actions">
      <button className="secondary" disabled={disabled} onClick={clone}>새 요청으로 복제</button>
      <button className="secondary" disabled={disabled} onClick={()=>run(async()=>{
        const file=await request(client,endpoint+"/status/download");check();
        download(file,board.title+"_제출현황.xlsx");
      })}>제출 현황 Excel</button>
      <button className="secondary" disabled={disabled||!checks.length} onClick={()=>run(audit)}>누락·수치 일괄 검사</button>
      {running&&<button disabled={stopped.current} onClick={()=>{stopped.current=true;note("현재 처리 후 중단합니다.");}}>중단</button>}
    </div>
    {result&&(issues?<details open><summary>최근 제출 {checks.length}곳 검사 · 확인 필요 {issues.length}곳 · 미제출 {board.total-checks.length}곳</summary>
      <small>원본과 대조 가능한 필수 항목과 표 합계를 검사했습니다. 반영 상태는 바뀌지 않습니다.</small>
      {issues.map(({target,item})=><div key={target.id}>
        <button className="collection-more" onClick={()=>inspect(target)}>{target.name} · {edition(item)} 상세</button>
        <Issues items={result.findings[item.source]}/>
      </div>)}</details>:<small>제출본이 바뀌었습니다. 새로 검사하세요.</small>)}
    {!!editions.length&&<>
      <details>
        <summary>원본 서식에 활용할 제출본 선택 · {selected.length}/{editions.length}</summary>
        <small>현재 반영된 판본만 선택됩니다. 검색 조건을 바꿔도 선택은 유지됩니다.</small>
        <div className="batch-actions">
          <input type="search" placeholder="기관명 찾기" aria-label="반영본 기관명 찾기" value={search} onChange={e=>query(e.target.value)}/>
          <button disabled={disabled} onClick={()=>change(editions.map(r=>r.item.source))}>전체 선택</button>
          <button disabled={disabled||!filtered.length} onClick={()=>change([...sources,...filtered.map(r=>r.item.source)])}>검색 결과 {filtered.length}건 추가</button>
          <button disabled={disabled} onClick={()=>change([])}>선택 해제</button>
        </div>
        <div className="batch-pick">{filtered.map(({name,item})=><label key={item.source}>
          <input type="checkbox" checked={sources.includes(item.source)} disabled={disabled} onChange={e=>
            change(e.target.checked?[...sources,item.source]:sources.filter(k=>k!==item.source))}/>{name} · {edition(item)}
        </label>)}</div>
        {!filtered.length&&<p>기관명과 아래 현황 필터를 확인하세요.</p>}
        <small>100건 또는 처리 용량을 넘으면 자동으로 나눕니다. 재작성은 파일당 10MiB, 합계 30MiB까지입니다. 전송 전 근거를 확인하세요.</small>
      </details>
      <div className="batch-actions">
        {fallback&&<button className="secondary" disabled={disabled} onClick={()=>run(()=>prepare("zip",originals))}>
          전체 반영본 ZIP · {originals.length}건</button>}
        {(!fallback||sources.length!==originals.length)&&<button className="secondary" disabled={disabled||!sources.length}
          onClick={()=>run(()=>prepare("zip"))}>선택 원본 ZIP</button>}
        <button className="secondary" disabled={disabled||!sources.length} onClick={()=>run(()=>prepare("hwpx"))}>선택 합본 HWPX</button>
        {formAgent&&<button className="secondary" disabled={disabled||!sources.length} onClick={()=>run(rewrite)}>반영한 제출본으로 최초 서식 작성</button>}
      </div>
      {part?.ids===ids&&<div className="batch-actions">
        <small>{part.groups.length}개로 분할했습니다. 각 파일을 선택해 받으세요.</small>
        {part.groups.map((g,i)=><button className="secondary" key={i} disabled={disabled}
          onClick={()=>run(()=>save(part.kind,g,"_"+(i+1)))}>{part.kind.toUpperCase()} {i+1} · {g.length}건</button>)}
      </div>}
    </>}
    {error?<p role="alert">{error}</p>:message&&<small role="status">{message}</small>}
  </section>;
}
