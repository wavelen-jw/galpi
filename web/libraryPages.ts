import {useEffect, useLayoutEffect, useRef, useState} from "react";
import type {Doc} from "./chatTypes";
import type {UploadItem} from "./uploadQueue";
import type {VersionActions} from "./Versions";

export function collectionRole(d:Pick<Doc,"collectionRoles">) {
  const roles={template:"원본 서식",draft:"기관 작성본",report:"종합보고서",combined:"전체 취합본",submission:"기관 제출본"};
  return d.collectionRoles?.map(role=>roles[role]).join(" · ");
}

// Invalidate other tabs without sharing a filename, account or document ID.
const changedKey="galpi-library-changed";
export function notifyLibraryChanged(){
  try{ localStorage.setItem(changedKey,String(Date.now())); }
  catch{ /* Focus and visibility events also revalidate the list. */ }
}
export function onLibraryChanged(refresh:()=>void){
  const changed=(event:StorageEvent)=>{if(event.key===changedKey)refresh();};
  window.addEventListener("storage",changed);
  return ()=>window.removeEventListener("storage",changed);
}

type Counts = {space:string|null; total:number}[];
export type LibraryHit={kind:"name"|"body"; before?:string; match?:string; after?:string};
type Page = {hits?:Record<string,LibraryHit>;docs:Doc[];before:number[]|null;counts?:Counts};

export function mergeDocs(old:Doc[],updates:Doc[]){
  const items=new Map(old.map(d=>[d.id,d]));
  for(const d of updates)items.set(d.id,d);
  return [...items.values()].sort((a,b)=>(b.created??0)-(a.created??0)||(b.seq??0)-(a.seq??0));
}

export function useLibraryPages(read:VersionActions["read"],enabled:boolean,workspace:string|null|undefined,
  query:string, latest:boolean, revision:number, counts=false, order="latest", kind="all", status="all") {
  const [page,setPage]=useState<Page>();
  // Counts cover all folders for this account, independent of the list filter.
  // An empty response confirms zero. Before the first response there is no count.
  const [totals,setTotals]=useState<Counts>();
  const [failed,setFailed]=useState(false);
  const [loading,setLoading]=useState(false);
  const [retry,reload]=useState(0);
  const request=useRef(0);
  const pending=useRef(false);
  const marker=useRef<HTMLButtonElement>(null);
  useEffect(()=>{
    if(!enabled||!counts)return;
    let timer:number;
    const resume=()=>{
      clearTimeout(timer);
      if(document.visibilityState==="visible")timer=window.setTimeout(()=>reload(n=>n+1),100);
    };
    const unsubscribe=onLibraryChanged(resume);
    window.addEventListener("focus",resume);
    document.addEventListener("visibilitychange",resume);
    return ()=>{
      clearTimeout(timer);
      unsubscribe();
      window.removeEventListener("focus",resume);
      document.removeEventListener("visibilitychange",resume);
    };
  },[enabled,counts]);
  const load=async(before?:number[])=>{
    if(pending.current)return;
    const id=++request.current;
    pending.current=true;
    setLoading(true);
    setFailed(false);
    try{
      const data=await read("/account/library/page","POST",{workspace,query,latest,before,oldest:order==="oldest",hancom:kind==="hancom",shared:status==="shared",confirmed:status==="confirmed"||undefined,archived:status==="archived",allowed:status==="allowed"?true:status==="blocked"?false:undefined,counts:counts&&!before}) as Page;
      if(id!==request.current)return;
      if(data.counts)setTotals(data.counts);
      setPage(old=>before&&old?{...data,hits:{...old.hits,...data.hits},docs:order==="oldest"?mergeDocs(old.docs,data.docs).reverse():mergeDocs(old.docs,data.docs)}:data);
    }catch{ if(id===request.current)setFailed(true); }
    finally{ if(id===request.current){pending.current=false;setLoading(false);} }
  };
  useLayoutEffect(()=>{
    if(!enabled)return;
    setPage(undefined);
    setFailed(false);
    const timer=window.setTimeout(()=>void load(),query?160:0);
    return ()=>{request.current++;pending.current=false;window.clearTimeout(timer);};
  },[read,enabled,workspace,query,latest,revision,retry,counts,order,kind,status]);

  useEffect(()=>{
    const node=marker.current;
    if(!enabled||!node||!page?.before||failed||loading)return;
    const id=request.current;
    const observer=new IntersectionObserver(entries=>{
      if(id===request.current&&entries.some(e=>e.isIntersecting))void load(page.before!);
    });
    observer.observe(node);
    return ()=>observer.disconnect();
  });

  function apply(items:UploadItem[]){
    if(!enabled)return;
    if(order!=="latest"||kind!=="all"||status!=="all"||query||!page||pending.current||items.some(item=>item.id&&!item.doc)){
      reload(n=>n+1);
      return;
    }
    const added=items.flatMap(i=>i.doc&&i.added?[i.doc]:[]);
    const heads=new Map<string,Doc>();
    const group=(d:Doc)=>JSON.stringify([d.workspace,d.series??d.id]);
    for(const d of mergeDocs([],added)){
      if(workspace!==undefined && d.workspace!==workspace)continue;
      if(!heads.has(group(d)))heads.set(group(d),d);
    }
    setPage(old=>old&&({...old,docs:mergeDocs(old.docs.filter(d=>!heads.has(group(d))),
      [...heads.values()].filter(d=>d.id===d.newest))}));
    const extra=new Map<string|null,number>();
    for(const d of added)if(d.position===1)extra.set(d.workspace??"",(extra.get(d.workspace??"")??0)+1);
    setTotals(old=>{
      if(!old)return old;
      const merged=new Map(old.map(c=>[c.space,c.total]));
      for(const [key,n] of extra)merged.set(key,(merged.get(key)??0)+n);
      return Array.from(merged,([space,total])=>({space,total}));
    });
  }
  return {hits:page?.hits,docs:page?.docs??[],total:(scope?:string|null)=>totals?.reduce((n,c)=>n+(scope===undefined||c.space===scope?c.total:0),0),
    failed,loading:enabled&&!page&&!failed,apply,more:!!page?.before,marker,
    next:()=>void load(page?.before??undefined),reload:()=>reload(n=>n+1)};
}
