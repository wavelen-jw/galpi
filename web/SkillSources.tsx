import {useEffect, useState} from "react";
import type {Chat, Turn} from "./chatTypes";
import type {HostAccess} from "./onedit";
import {Icon} from "./ui";
import "./skillSources.css";

export type SelectedTurn = {
  chat:string; id:string; role:"both"|"request"|"revision"|"final"; question:string; answer:string; label:string;
};
type Props = {auth:HostAccess; selected:SelectedTurn[]; change:(turns:SelectedTurn[])=>void; disabled:boolean};
const modes = ["대화 전체","일부 구간","업무 흐름"] as const;
const roles = {both:"문답",request:"최초 요청",revision:"수정 요청",final:"최종 채택 답변"};
const short = (text:string) => text.trim().replace(/\s+/g," ").slice(0,70);

function Excerpt({part}:{part:SelectedTurn}) {
  return <details>
    <summary>{part.label.split(" · ").at(-1)} · {short(part.question || part.answer)}</summary>
    {part.question && <p><b>요청</b>{part.question}</p>}
    {part.answer && <p><b>답변</b>{part.answer}</p>}
  </details>;
}

function ChooseTurns({chat, replace, add}:{chat:Chat; replace:boolean; add:(parts:SelectedTurn[])=>void}) {
  const turns = chat.turns.filter(t=>t.status==="completed");
  const [mode,setMode] = useState<typeof modes[number]>("대화 전체");
  const [first,setFirst] = useState(0);
  const [last,setLast] = useState(turns.length-1);
  const [final,setFinal] = useState(-1);
  const [revisions,setRevisions] = useState<number[]>([]);
  if (!turns.length) return <small>답변이 완료된 문답이 없습니다.</small>;

  // Never copy the other half of a workflow turn into a draft, even as a preview label.
  function part(i:number, role:SelectedTurn["role"]):SelectedTurn {
    const t = turns[i];
    return {chat:chat.id,id:t.id,role,label:(chat.title || "대화")+" · "+(i+1)+"번째 "+roles[role],
      question:role==="final" ? "" : t.question, answer:role==="both" || role==="final" ? t.answer : ""};
  }
  const flow = mode==="업무 흐름";
  const parts = flow ? [part(first,"request"),
    ...revisions.filter(i=>i>first && i<=final).sort((a,b)=>a-b).map(i=>part(i,"revision")),
    ...(final<first ? [] : [part(final,"final")])]
    : turns.flatMap((_,i)=>mode==="대화 전체" || (i>=first && i<=last) ? [part(i,"both")] : []);
  const option = (t:Turn,i:number,answer=false) =>
    <option value={i} key={t.id}>{i+1}. {short(answer?t.answer:t.question)}</option>;
  return <>
    <div className="source-modes" role="group" aria-label="대화 선택 방법">
      {modes.map(m=><button key={m} type="button" aria-pressed={mode===m} onClick={()=>setMode(m)}>{m}</button>)}
    </div>
    {mode!=="대화 전체" && <div className="source-range">
      <label>{flow?"최초 요청":"시작 문답"}
        <select value={first} onChange={e=>{
          const n=Number(e.target.value);
          setFirst(n); setLast(Math.max(last,n)); if(final<n)setFinal(-1);
          setRevisions(revisions.filter(i=>i>n));
        }}>{turns.map((t,i)=>option(t,i))}</select>
      </label>
      <label>{flow?"최종 채택 답변":"끝 문답"}
        <select value={flow?final:last} onChange={e=>{
          const n=Number(e.target.value);
          if(flow){setFinal(n);setRevisions(revisions.filter(i=>i<=n));}else setLast(n);
        }}>
          {flow && <option value={-1}>답변을 선택하세요</option>}
          {turns.map((t,i)=>i>=first && option(t,i,flow))}
        </select>
      </label>
    </div>}
    {flow && final>first && <>
      <small>참고할 수정 요청을 모두 고르세요. 중간 답변은 제외됩니다.</small>
      <div className="source-scroll">
        {turns.map((t,i)=>i>first && i<=final && <label key={t.id} className="source-revision">
          <input type="checkbox" checked={revisions.includes(i)} onChange={e=>setRevisions(e.target.checked ?
            [...revisions,i] : revisions.filter(n=>n!==i))}/><span>{i+1}. {t.question}</span>
        </label>)}
      </div>
    </>}
    <div className="source-scroll">{parts.map(p=><Excerpt key={p.id+p.role} part={p}/>)}</div>
    <button type="button" className="secondary" disabled={flow && final<first} onClick={()=>add(parts)}>
      {replace?"이 대화 선택 변경":"대화 추가"} · {parts.length}개 항목
    </button>
  </>;
}

function SourceChoice({chat,open}:{chat:Chat;open:()=>void}) {
  const {match}=chat;
  const snippet=match && <>{match.before}<mark>{match.hit}</mark>{match.after}</>;
  const time=match?.created??chat.updated;
  return <button type="button" className="source-row" onClick={open}>
    <span className="search-content">
      <b>{match?.kind==="title"?snippet:chat.title || "제목 없는 대화"}</b>
      {match && match.kind!=="title" && <span className="search-excerpt">{snippet}</span>}
      <small>{match && (match.kind==="title"?"대화 제목 · ":match.kind==="question"?"내 질문 · ":"AI 답변 · ")}
        {!!time && new Date(time*1000).toLocaleDateString("ko-KR",{timeZone:"Asia/Seoul"})}</small>
    </span>
    <Icon name="right" size={15}/>
  </button>;
}

function Browser({auth,selected,change}:Omit<Props,"disabled">) {
  const [query,setQuery] = useState("");
  const [id,setId] = useState("");
  const [retry,setRetry] = useState(0);
  const [result,setResult] = useState<Chat[]|Chat|"error"|null>(null);
  const path = id ? "/chats/"+encodeURIComponent(id) : "/chats?q="+encodeURIComponent(query.trim());
  useEffect(()=>{
    const controller = new AbortController();
    const {signal} = controller;
    setResult(null);
    const timer = window.setTimeout(async()=>{
      try {
        const res = await fetch(auth.apiRoot+path,{headers:auth.headers,signal,cache:"no-store",redirect:"error"});
        if (!res.ok) throw new Error();
        const data = await res.json();
        if (!signal.aborted) setResult(data);
      } catch {
        if (!signal.aborted) setResult("error");
      }
    },id || !query.trim() ? 0 : 250);
    return ()=>{window.clearTimeout(timer);controller.abort();};
  },[auth.apiRoot,auth.headers,path,id,query,retry]);

  return <>
    {id ? <div className="source-row">
      <b>{result && typeof result==="object" && !Array.isArray(result) ? result.title : "대화"}</b>
      <button type="button" onClick={()=>setId("")}>목록으로</button>
    </div> : <input type="search" aria-label="기존 대화 검색" placeholder="제목이나 대화 내용 검색" autoComplete="off"
      value={query} onChange={e=>setQuery(e.target.value)} onKeyDown={e=>{if(e.key==="Enter")e.preventDefault();}}/>}
    {!result ? <small role="status">불러오는 중…</small> : result==="error" ?
      <div role="alert">대화를 불러오지 못했습니다. <button type="button" onClick={()=>setRetry(retry+1)}>다시 시도</button></div>
      : Array.isArray(result) ? <>
        <small role="status">{!result.length?"대화가 없습니다.":query.trim()?"검색 결과 "+result.length+"건":"최근 대화"}</small>
        <div className="source-scroll">
          {result.map(c=><SourceChoice key={c.id} chat={c} open={()=>setId(c.id)}/>)}
        </div>
      </> : <ChooseTurns key={result.id} chat={result} replace={selected.some(s=>s.chat===result.id)}
        add={parts=>{change([...selected.filter(s=>s.chat!==result.id),...parts]);setId("");}}/>}
  </>;
}

export function SkillSources({auth,selected,change,disabled}:Props) {
  const [open,setOpen] = useState(false);
  const chats = [...new Set(selected.map(s=>s.chat))];
  return <details className="skill-sources" onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>기존 대화{chats.length>0 && " · "+chats.length+"건 선택"}</summary>
    {open && <fieldset disabled={disabled}>
      <small>선택한 문답만 초안 작성에 사용합니다. 원래 대화와 정답은 시험 질문에 자동으로 넣지 않습니다.</small>
      {chats.map(id=>{
        const parts=selected.filter(s=>s.chat===id);
        return <div key={id} className="source-row">
          <details><summary>{parts[0].label.split(" · ").slice(0,-1).join(" · ")} · {parts.length}개 항목</summary>
            <div className="source-scroll">{parts.map(p=><Excerpt key={p.id+p.role} part={p}/>)}</div>
          </details>
          <button type="button" onClick={()=>change(selected.filter(s=>s.chat!==id))}>제외</button>
        </div>;
      })}
      <Browser key={auth.apiRoot} auth={auth} selected={selected} change={change}/>
    </fieldset>}
  </details>;
}
