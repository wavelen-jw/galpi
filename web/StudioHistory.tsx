import {useState} from "react";
import type {Chat, Turn} from "./chatTypes";
import {Body} from "./messages";
import {explain, hostApi, type HostAccess} from "./onedit";
import {getStudioData} from "./studioRun";

type Item=Pick<Turn,"id"|"status"> & {chat:string;title:string;created:number};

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
    </section>:<div>
      {!items.length && !pending && <small>아직 제작 기록이 없습니다.</small>}
      {items.map(item=><button key={item.id} disabled={pending} onClick={()=>void load(0,item)}>
        <small>{new Date(item.created*1000).toLocaleString("ko-KR")}</small>
        {item.title}{item.status!=="completed" && " · 미완료"}
      </button>)}
      {more && <button className="secondary" disabled={pending} onClick={()=>void load(items.length)}>더 보기</button>}
    </div>}
  </details>;
}
