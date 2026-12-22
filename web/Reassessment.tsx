import { useEffect, useState } from "react";

const tasks = {
  W: ["업무계획", 11],
  A: ["국회답변", 7],
  C: ["AI 주민공동체센터", 73],
  R: ["공유보고서", 69],
} as const;
type Task = keyof typeof tasks;
type Original = {number: number; question: string; answer: string; document: string};
type Entry = {
  model: string; group: string; note: string; score: number | null;
  source: Original | null; repeat?: Original; scores?: number[];
};
type Comparison = {position: string; entries: Entry[]};

function Transcript({source, run}: {source: Original; run?: string}) {
  // Treat the archived text as inert text, including Markdown links and HTML.
  return <div className="review-original">
    {run && <h4>{run}</h4>}
    <strong>사용자 질문 · 원문 {source.number}턴</strong>
    <pre>{source.question}</pre>
    {source.answer && <><strong>답변</strong><pre>{source.answer}</pre></>}
    {source.document && <><strong>편집본</strong><pre>{source.document}</pre></>}
    {!source.answer && !source.document && <p>보관된 답변이 없습니다.</p>}
  </div>;
}

export function Reassessment() {
  const [task,setTask] = useState<Task>("W");
  const [turn,setTurn] = useState(1);
  const [pair,setPair] = useState([0,1]);
  const [data,setData] = useState<Comparison>();
  const [issue,setIssue] = useState("");
  const position = task + turn;
  const total = tasks[task][1];
  useEffect(() => {
    const ctrl = new AbortController();
    setIssue("");
    fetch("/api/demo/archive/reassessment/" + position, {signal: ctrl.signal, cache: "no-store"})
      .then(async response => {
        if (ctrl.signal.aborted) return;
        if (!response.ok) {
          setData(undefined);
          if (response.status === 404 && position === "W1") return; // Older archives.
          setIssue(response.status === 401 ? "열람 시간이 끝났습니다. 다시 인증해 주세요." : "원문을 불러오지 못했습니다.");
          return;
        }
        const result: Comparison = await response.json();
        if (result.position !== position || result.entries.length !== 9) throw Error();
        if (!ctrl.signal.aborted) setData(result);
      }).catch(() => {
        if (!ctrl.signal.aborted) setIssue("원문을 불러오지 못했습니다.");
      });
    return () => ctrl.abort();
  }, [position]);

  if (issue) return <div role="alert">{issue} <button onClick={()=>location.reload()}>다시 열기</button></div>;
  if (!data) return null;
  const ready = data.position === position;
  const [a,b] = pair.map(i=>data.entries[i]);
  return <details className="review-round">
    <summary>9종 원문 비교 · 4개 업무</summary>
    <div className="review-position">
      <select aria-label="비교 업무" value={task} onChange={e=>{setTask(e.target.value as Task);setTurn(1);}}>
        {Object.entries(tasks).map(([k,[title]])=><option key={k} value={k}>{title}</option>)}
      </select>
      <button disabled={turn===1} onClick={()=>setTurn(turn-1)}>이전</button>
      <select aria-label="비교 턴" value={turn} onChange={e=>setTurn(Number(e.target.value))}>
        {Array.from({length:total},(_,i)=><option key={i} value={i+1}>{task}{i+1}턴</option>)}
      </select>
      <button disabled={turn===total} onClick={()=>setTurn(turn+1)}>다음</button>
    </div>
    <p role="status">{!ready ? "원문을 불러오는 중…" : !a.source || !b.source ? "한쪽에 이 턴의 기록이 없습니다." :
      a.group===b.group ? "같은 질문을 비교합니다." : "같은 위치에 서로 다른 질문이 있습니다."}</p>
    <div className="review-pair">
      {pair.map((idx,side)=>{
        const entry=data.entries[idx];
        return <article key={side}>
          <select aria-label={(side?"오른쪽":"왼쪽")+" 원문"} value={idx}
            onChange={e=>setPair(pair.map((v,i)=>i===side?Number(e.target.value):v))}>
            {data.entries.map((item,i)=><option value={i} key={item.model}>{item.model}</option>)}
          </select>
          {ready && <>
            <p>{entry.score===null ? "미채점 · "+entry.note : entry.score+" / 4점"}</p>
            {entry.source ? <Transcript source={entry.source}
              run={entry.scores && "실행 ① · "+entry.scores[0]+"점"}/> : <p>원문 기록 없음</p>}
            {entry.repeat && <Transcript source={entry.repeat} run={"실행 ② · "+entry.scores?.[1]+"점"}/>}
          </>}
        </article>;
      })}
    </div>
  </details>;
}
