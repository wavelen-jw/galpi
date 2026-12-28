import {useState} from "react";
import {Modal,Icon} from "./ui";
import {contactLabels,layouts,pressOverlap,type Press} from "./pressRelease";
import type {TemplateFile} from "./onedit";

export function PressEditor({draft,close,busy,error,preview,templates,mergeRejected}:{
  templates:TemplateFile[];mergeRejected?:boolean;
  draft:Press;close:()=>void;busy:boolean;error:string;preview:(d:Press)=>void;
}) {
  const [value,set]=useState(draft);
  const overlap=pressOverlap(value);
  const [keep,confirmKeep]=useState(false);
  const update=(patch:Partial<Press>)=>set(old=>({...old,...patch}));
  const available=templates.filter(t=>t.method==="press-release" && t.layout);
  const pinned=available.find(t=>t.handle===value.reference);
  const stale=value.reference && !pinned;
  const conflict=value.layout==="joint" ? value.online||value.print||value.edition : value.joint;
  const canMerge=value.layout==="split" || value.layout==="edition" &&
    value.contacts.length>1 && value.contacts.every(r=>r[0]===value.contacts[0]?.[0]);
  function field(k:"title"|"subheads"|"body"|"agency"|"distributed"|"print"|"edition"|"online"|"joint"|"appendix",label:string,rows=0) {
    const props={"aria-label":label,value:value[k],onChange:(e:{target:{value:string}})=>{confirmKeep(false);update({[k]:e.target.value});}};
    return <label>{label}{rows ? <textarea rows={rows} {...props}/> : <input {...props}/>}</label>;
  }
  return <Modal title="보도자료 서식" variant="press-panel" close={close}>
    <div className="panel-body">
      <p>제목·부제와 본문을 확인하세요. 빈칸은 그대로 두고, 채팅 원문은 유지합니다.</p>
      <fieldset disabled={busy}>
        {(available.length>0 || stale) && <>
          <label>저장된 문서에서 보도시점 배치 가져오기
            <select value={value.reference||""} onChange={e=>{
              const source=available.find(t=>t.handle===e.target.value);
              update({layout:source?.layout??draft.layout,reference:source?.handle});
            }}>
              <option value="">직접 설정</option>
              {available.map(t=><option key={t.handle} value={t.handle}>{t.name} · v{t.version} · {layouts[t.layout!]}</option>)}
            </select>
          </label>
          {pinned && <p>표 배치만 사용합니다. 기존 본문·시각·그림·연락처는 가져오지 않습니다.</p>}
          {stale && <p role="alert">연결한 서식이 바뀌었습니다. 보도시점 배치를 다시 선택하세요.</p>}
        </>}
        <div className="press-fields">
          <label>보도시점 배치<select aria-label="보도시점 배치" value={value.layout}
            onChange={e=>update({layout:e.target.value as Press["layout"],reference:undefined})}>
            {Object.entries(layouts).map(([id,label])=><option key={id} value={id}>{label}</option>)}
          </select></label>
          {field("agency","발표 기관")}{field("distributed","배포일")}
          {(value.layout==="joint" || conflict) && field("joint","공통 보도시점")}
          {(value.layout!=="joint" || conflict) &&
            <>{field("online","온라인 보도시점")}{field("print","지면 보도일")}{field("edition","판종")}</>}
        </div>
        {conflict && <p className="doc-warning">보도시점이 사라지지 않도록 이전 입력도 표시합니다.
          {value.layout==="joint"?"공통 보도시점을 확인하고 온라인·지면·판종 칸을 비워 주세요.":"온라인·지면 시점을 확인하고 공통 칸을 비워 주세요."}</p>}
        {canMerge && <label className="table-style"><input type="checkbox" checked={!!value.simpleTables}
          onChange={e=>update({simpleTables:e.target.checked})}/>세로 병합 없이 일반 표로 작성</label>}
        {!value.title.trim() && <p role="status">제목을 입력하세요. 본문 첫 줄과 같으면 중복을 정리할 수 있습니다.</p>}
        {overlap!==undefined && !keep && <div role="alert">
          <p>본문 앞에 제목 또는 부제가 반복됩니다.</p>
          <button type="button" className="secondary" disabled={!overlap.trim()} onClick={()=>update({body:overlap})}>본문에서 중복 제거</button>
          <button type="button" className="secondary" onClick={()=>confirmKeep(true)}>그대로 유지</button>
        </div>}
        {field("title","제목")}{field("subheads","부제",2)}{field("body","본문",9)}
        {(value.notes.length>0 || value.check.length>0) && <details className="writing-detail">
          <summary>분리한 표시·메모 {value.notes.length}개 · 원문 확인 {value.check.length}개</summary>
          {value.check.length>0 && <p>본문에 유지한 부분을 확인하세요.{"\n"}{value.check.join("\n")}</p>}
          {value.notes.length>0 && <p>문서에서 분리한 내용{"\n"}{value.notes.join("\n")}</p>}
        </details>}
        <details className="writing-detail" open={value.contacts.some(row=>row[0]||row[3])||undefined}>
          <summary>담당 부서 · {value.contacts.length}행</summary>
          {value.contacts.map((row,i)=><div key={i} className="press-contact">
            {row.map((cell,j)=><label key={j}>{contactLabels[j]}
              <input value={cell} onChange={e=>update({contacts:value.contacts.map((old,n)=>n===i ?
                old.map((s,c)=>c===j?e.target.value:s): old)})}/>
            </label>)}
            <button type="button" aria-label={(i+1)+"행 제외"}
              onClick={()=>update({contacts:value.contacts.filter((_,n)=>n!==i)})}><Icon name="cross" size={15}/></button>
          </div>)}
          <button className="secondary" type="button" onClick={()=>update({contacts:[...value.contacts,["","","","",""]]})}>행 추가</button>
        </details>
        <details className="writing-detail" open={!!value.appendix || undefined}>
          <summary>별첨·참고자료</summary>{field("appendix","담당 부서 뒤에 넣을 내용",4)}
        </details>
      </fieldset>
    </div>
    <div className="doc-foot">
      {error && <span role="alert">{error}</span>}
      <button disabled={busy} className="secondary" onClick={close}>취소</button>
      <button disabled={busy || (overlap!==undefined && !keep) || !!stale || !!conflict || !value.title.trim() || !value.body.trim()} className="primary"
        onClick={()=>preview(canMerge && !value.simpleTables && mergeRejected ? {...value,simpleTables:true} : value)}>
        {busy?"조판 중…":canMerge && !value.simpleTables && mergeRejected?"일반 표로 열기":"한글 문서 열기"}
      </button>
    </div>
  </Modal>;
}
