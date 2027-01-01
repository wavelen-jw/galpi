import {useEffect, useState} from "react";
import type {HostAccess} from "./onedit";
import "./skillMarket.css";

export type MarketFields = {
  documentStyle?:"press"|"public-report"|"spoken";
  tags?:string[];
  outputType?:string;
  connection?:{id:string;purpose:string;required:boolean};
};
type Source = {id:string;name:string;host:string};
type Sources = {key:string;items:Source[];error?:boolean};

export function normalizedMarket({tags,outputType,connection,documentStyle}:MarketFields):MarketFields {
  return {documentStyle,
    tags:[...new Set(tags?.map(t=>t.trim()).filter(Boolean))],
    outputType:outputType?.trim()??"",
    connection:connection && {id:connection.id, purpose:connection.purpose.trim(), required:connection.required},
  };
}
export function validMarket(value:MarketFields) {
  const {tags=[],outputType="",connection}=normalizedMarket(value);
  return tags.length<=8 && tags.every(t=>t.length<=24) && outputType.length<=40 &&
    (!connection || !!connection.id && !!connection.purpose && connection.purpose.length<=160);
}

// Only the local permission-filtered list. Never contact an external service
// when opening, editing, saving or adding a skill.
export function useMarketSources(auth:HostAccess, model:string|undefined, workspace:string, active:boolean) {
  const account=auth.headers["X-Galpi-Workspace"];
  const key=JSON.stringify([account,model,workspace]);
  const [data,set]=useState<Sources>();
  const [version,reload]=useState(0);
  const enabled=!!(active && account && model);
  useEffect(()=>{
    if(!enabled)return;
    const controller=new AbortController();
    set(undefined);
    void fetch("/work/connectors",{
      method:"POST",cache:"no-store",redirect:"error",signal:controller.signal,
      headers:{"X-Galpi-Workspace":account,"Content-Type":"application/json"},
      body:JSON.stringify({action:"list",model,workspace}),
    }).then(async response=>{
      if(!response.ok)throw Error();
      const body=await response.json();
      if(!controller.signal.aborted)set({items:body.items,key});
    }).catch(()=>{if(!controller.signal.aborted)set({key,items:[],error:true});});
    return ()=>controller.abort();
  },[enabled,account,model,workspace,key,version]);
  const current=enabled && data?.key===key ? data : undefined;
  return {enabled,items:current?.items??[],loading:enabled && !current,error:current?.error,
    retry:()=>reload(v=>v+1)};
}

export function MarketEditor({auth,value,onChange,model,workspace=""}:{
  auth:HostAccess;value:MarketFields;onChange:(fields:MarketFields)=>void;model?:string;workspace?:string;
}) {
  const {tags=[],outputType="",connection}=value;
  const catalog=useMarketSources(auth,model??auth.apiRoot.match(/^\/work\/([^/]+)\/api$/)?.[1],workspace,true);
  const change=(patch:Partial<MarketFields>)=>onChange({...value,tags,outputType,connection,...patch});
  const source=catalog.items.find(s=>s.id===connection?.id);
  return <section className="market-editor">
    <div className="market-categories">
      <label>업무 태그
        <input aria-label="업무 태그" value={tags.join(",")} placeholder="쉼표로 구분" maxLength={256}
          onChange={e=>change({tags:e.target.value.split(",")})}/>
      </label>
      <label>결과물 유형
        <input maxLength={40} value={outputType} onChange={e=>change({outputType:e.target.value})}/>
      </label>
    </div>
    <small role={!validMarket({tags,outputType})?"alert":undefined}>업무 태그는 24자 이내로 8개까지 입력할 수 있습니다.</small>
    {(catalog.enabled || connection) && <details className="skill-options" open={!!connection || undefined}>
      <summary>자료원 연결 · {source?.name ?? (connection ? "연결 확인 필요" : "선택 사항")}</summary>
      <label>연결할 자료원
        <select value={connection?.id??""} disabled={catalog.loading || !connection && !catalog.items.length}
          onChange={e=>change({connection:e.target.value?{id:e.target.value,purpose:"",required:false}:undefined})}>
          <option value="">{catalog.loading?"목록 확인 중…":"연결 안 함"}</option>
          {connection && !source && <option value={connection.id} disabled>
            {catalog.loading?"목록 확인 중…":"현재 이용할 수 없는 자료원"}
          </option>}
          {catalog.items.map(s=><option key={s.id} value={s.id}>{s.name}</option>)}
        </select>
      </label>
      {catalog.error ? <small role="alert">자료원 목록을 불러올 수 없습니다. <button type="button"
        className="market-retry" onClick={catalog.retry}>다시 확인</button></small> :
        !catalog.loading && !catalog.items.length && <small>현재 모델에서 이용할 수 있는 자료원이 없습니다.</small>}
      {connection && <>
        <label>조회 목적
          <input maxLength={160} required placeholder="어떤 정보를 확인해야 하는지 적으세요" value={connection.purpose}
            onChange={e=>change({connection:{...connection,purpose:e.target.value}})}/>
        </label>
        {!connection.purpose.trim() && <small role="alert">자료원을 연결하려면 조회 목적을 입력하세요.</small>}
        <label className="market-required"><input type="checkbox" checked={connection.required}
          onChange={e=>change({connection:{...connection,required:e.target.checked}})}/>이 자료원에서 조회한 결과가 있어야 사용</label>
        <small>공유하면 조회 목적과 필수 여부도 공개됩니다. 각 사용자가 본인 권한으로 직접 검색합니다.</small>
      </>}
    </details>}
  </section>;
}
