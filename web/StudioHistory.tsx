import {localTime} from "./versionLabel";
import {useEffect, useState} from "react";
import type {Chat, Ref, Turn} from "./chatTypes";
import {Body} from "./messages";
import {explain, hostApi, type HostAccess} from "./onedit";
import {getStudioData} from "./studioRun";

type Item=Pick<Turn,"id"|"status"> & {chat:string;title:string;created:number};

// The citation API checks the current grant and returns the exact saved edition.
// Opening a past result never repeats the external lookup.
function CitationBody({auth,turn,number}:{auth:HostAccess;turn:string;number:number}) {
  const [row,set]=useState<Ref|null>();
  useEffect(()=>{
    let active=true;
    getStudioData<Ref>(auth,"/turns/"+encodeURIComponent(turn)+"/references/"+number)
      .then(value=>{if(active)set(value);}).catch(()=>{if(active)set(null);});
    return ()=>{active=false;};
  },[auth,turn,number]);
  if(row===undefined)return <small role="status">출처를 확인하는 중…</small>;
  if(!row)return <small role="alert">원문을 열 수 없습니다. 자료원 이용 권한을 확인하세요.</small>;
  return <>
    {row.url?.startsWith("https://") && <a href={row.url} rel="noopener noreferrer" target="_blank">출처 열기 ↗</a>}
    <p>{row.excerpt}</p>
  </>;
}

export function StudioCitation({auth,turn}:{auth:HostAccess;turn:Turn}) {
  const [expanded,toggle]=useState(false);
  const index=turn.refs.findIndex(ref=>ref.source.startsWith("C."));
  if(index<0)return <small>외부 조회 자료 없음</small>;
  const row=turn.refs[index];
  return <details className="trial-citation" onToggle={e=>toggle(e.currentTarget.open)}>
    <summary>외부 조회 포함 · [S{index+1}] {row.title}
      {row.version && <> · 판본 {row.version}</>}</summary>
    {expanded && <CitationBody auth={auth} turn={turn.id} number={index+1}/>}
  </details>;
}

export function StudioHistory({auth}:{auth:HostAccess}) {
  const [items,list]=useState<Item[]>([]);
  const [more,next]=useState(false);
  const [selected,select]=useState<Turn>();
  const [error,issue]=useState("");
  const [pending,lock]=useState(false);
  async function load(offset:number,item?:Item) {
    lock(true);issue("");
    try {
      if(item) {
        const data=await getStudioData<Chat>(auth,"/chats/"+encodeURIComponent(item.chat));
        select(data.turns.find(t=>t.id===item.id));
      } else {
        const page=await hostApi<{items:Item[];more:boolean}>(auth,"studio-history",{offset});
        list(offset?[...items,...page.items]:page.items);next(page.more);
        if(!offset)select(undefined);
      }
    }catch(e){issue(explain(e));}finally{lock(false);}
  }
  return <details className="studio-history" onToggle={e=>{if(e.currentTarget.open)void load(0);}}>
    <summary>제작 기록 · 내 초안과 시험</summary>
    {error && <small role="alert">{error}</small>}
    {pending && <small role="status">불러오는 중…</small>}
    {selected?<section>
      <button className="secondary" onClick={()=>select(undefined)}>기록 목록</button>
      <p>{selected.question}</p><Body text={selected.answer || "완료된 답변이 없습니다."}/>
      {selected.refs.some(r=>r.source.startsWith("C.")) && <StudioCitation auth={auth} turn={selected} key={selected.id}/>}
    </section>:<div>
      {!items.length && !pending && <small>아직 제작 기록이 없습니다.</small>}
      {items.map(item=><button key={item.id} disabled={pending} onClick={()=>void load(0,item)}>
        <small>{localTime(item.created*1000)}</small>
        {item.title}{item.status!=="completed" && " · 미완료"}
      </button>)}
      {more && <button className="secondary" disabled={pending} onClick={()=>void load(items.length)}>더 보기</button>}
    </div>}
  </details>;
}
