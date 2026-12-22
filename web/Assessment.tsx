import { useState } from "react";
import { Brand, Icon } from "./ui";
import { exampleTitle, groupOf, sections } from "./sidebar";
import type { Example } from "./chatTypes";
import { hosted } from "./site";
import { SERVICE_NAME, SERVICE_SHORT_NAME } from "./serviceName";
import { Reassessment } from "./Reassessment";

const reference="/model-assessment/reference/";
const compare="/model-assessment/compare/";
export const reader = hosted && (location.pathname===reference || location.pathname===compare || location.hash.startsWith("#example="));
export function readerPath(item:Example) {
  return (item.kind==="reference"?reference:compare)+"#example="+encodeURIComponent(item.id);
}

export function Assessment({items,open,issue,logout,separate}:{items:Example[]|null;open:(item:Example)=>void;issue:string;logout:()=>void;separate?:boolean}){
  const [query,setQuery]=useState("");
  const q=query.trim().toLocaleLowerCase();
  const ref=location.pathname===reference;
  const groups=sections.filter(([k])=>(k==="reference")===ref).map(([kind,name])=>({
    name, items:items?.filter(it=>groupOf(it)===kind && (!q ||
      [it.title,it.subtitle,name].some(s=>s?.toLocaleLowerCase().includes(q)) ||
      it.turns.some(t=>t.question.toLocaleLowerCase().includes(q)||t.answer.toLocaleLowerCase().includes(q))))??[],
  })).filter(g=>g.items.length);
  return <main className="assessment">
    <div className="assessment-inner">
      <div className="assessment-bar"><a href="/" aria-label={SERVICE_NAME+" 홈"}><Brand size={26}/>{SERVICE_SHORT_NAME}</a><button onClick={logout}>{separate?"평가 자료 잠그기":"로그아웃"}</button></div>
      <a className="to-summary" href="/model-assessment/">← 모델 종합평가</a>
      <h1>{ref?"정답지 대화":"답변 비교"}</h1>
      <p>{ref?"비교 기준으로 사용한 대화와 원본 첨부 파일을 확인하세요.":"모델별로 보관된 대화를 선택해 질문과 실제 답변을 확인하세요."}</p>
      <div className="review-tools">
        <a href={reference} aria-current={ref?"page":undefined}>정답지 대화</a>
        <a href={compare} aria-current={!ref?"page":undefined}>답변 비교</a>
        <label className="search-field"><Icon name="search" size={17}/><input type="search" aria-label="평가 대화 검색"
          placeholder="제목 또는 내용 검색" value={query} onChange={e=>setQuery(e.target.value)}/></label>
      </div>
      {!ref && items && !issue && !q && <Reassessment/>}
      {issue?<div role="alert">{issue} <button className="secondary" onClick={()=>location.reload()}>다시 시도</button></div>:
        !items?<p role="status">대화를 불러오는 중…</p>:!groups.length?<p>표시할 대화가 없습니다.</p>:null}
      {groups.map(g=><section key={g.name}>
        {!ref&&<h2>{g.name.split(" · ")[0]}</h2>}
        {g.items.map(item=><a className="review-link" key={item.id} href={readerPath(item)}
          onClick={e=>{if(!e.metaKey&&!e.ctrlKey&&!e.shiftKey){e.preventDefault();open(item);}}}>
          <span>{exampleTitle(item)}</span><small>{item.turns.length}턴</small><Icon name="right" size={14}/></a>)}
      </section>)}
    </div>
  </main>;
}
