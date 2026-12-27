import { useEffect, useRef, useState } from "react";
import type { Editor } from "./onedit";
import { retained, type TableChange } from "./forms";
import { Modal } from "./ui";

type Active = Extract<NonNullable<Editor["review"]>,{kind:"form"}>;
type Props = {
  editor: Editor;
  item: Active;
  approve: () => Promise<void>;
  run: (action: () => Promise<unknown>) => Promise<void>;
  source: (turn: string, id: number) => void;
};
const category:Record<string,string>={
  check:"확인 필요",calculation:"계산 확인",unsupported:"자동 편집 불가",
  unchanged:"변경 없음",evidence:"근거 확인"
};
const reason:Record<string,string> = {
  NESTED_TABLE:"중첩 표", MULTI_PARAGRAPH:"복수 문단", MIXED_STYLE:"혼합 글자 서식",
  PROTECTED:"보호 영역", CONTROL:"개체·필드 포함", UNKNOWN_INSERT_STYLE:"입력 서식 불명",
  INVALID_GRID:"격자 불일치", CONTENT_LIMIT_EXCEEDED:"읽기 범위 초과",
  FONT_FIDELITY_UNVERIFIED:"사용 환경의 글꼴에 따라 줄바꿈이 달라질 수 있습니다.",
  TABLE_REFLOW:"본문에 맞춰 표의 위치나 크기가 바뀝니다.",
  EXISTING_LAYOUT_EXCEPTION:"원본에도 경계를 넘는 부분이 있습니다. 변경 전후를 확인하세요.",
  TABLE_IN_BOTTOM_MARGIN:"표 하단이 원래 비어 있던 아래쪽 여백으로 이동합니다.",
  PAGE_COUNT_CHANGED:"문서 쪽수가 달라집니다.",
  UNVERIFIED:"서식 확인 불가",
};

function LayoutInfo({table}: {table:TableChange}) {
  const box=(r:TableChange["before"])=>(
    (r.page===r.lastPage?r.page:r.page+"–"+r.lastPage)+"쪽 · "+
    r.width/10+" × "+r.height/10+" px · 위치 "+r.x/10+", "+r.y/10
  );
  return <details className="form-layout">
    <summary>표와 셀의 변경 전후 배치</summary>
    {([table,table.cell]).map((item,i)=><div key={i}>
      <b>{i===0?"표":"셀"}</b> · 작성 전 {box(item.before)}<br/>작성 후 {box(item.after)}
    </div>)}
  </details>;
}

export function FormReview({editor:e,item,approve,run,source}:Props) {
  const {draft,values,turn,proposal,binding,grant,failure}=item;
  const panel=useRef<HTMLDivElement>(null);
  const changed=!!item.invalidating;
  const [expired,setExpired]=useState(false);
  const [pages,setPages]=useState(false);
  const [edits,setEdits]=useState(()=>draft.items.map(v=>{
    const selected=values.find(x=>x.ref===v.ref);
    return {ref:v.ref,to:selected?.to??v.ref,enabled:!!selected,value:selected?.value??v.value};
  }));
  useEffect(()=>{
    setExpired(false);
    if(panel.current) panel.current.scrollTop=0;
    if(!grant)return;
    const timer=window.setTimeout(()=>setExpired(true),Math.max(0,grant.expiresAt-Date.now()));
    return ()=>window.clearTimeout(timer);
  },[item,grant]);
  function update(ref:string,patch:{enabled?:boolean;value?:string;to?:string}) {
    void e.invalidateForm(item);
    setEdits(old=>old.map(row=>row.ref===ref?{...row,...patch}:row));
  }
  const picked=edits.filter(row=>row.enabled).map(({ref,to,value})=>({ref,to,value}));
  const duplicate=new Set(picked.map(row=>row.to)).size!==picked.length;
  const invalid=picked.some(v=>!v.value.trim() || /[\n\r\t]/.test(v.value) ||
    [...v.value].length>4000 || draft.choices.find(i=>i.ref===v.to)?.before===v.value);
  const layout=proposal?.layout;
  const excluded=edits.length-picked.length;
  const noEdits=edits.length===0;
  const keep=retained(draft.holds);
  const pageView=!!draft.request?.showPreview && !!layout?.tables && !changed && !expired;
  const total=picked.reduce((n,row)=>n+[...row.value].length,0);
  const ready=!!grant && !expired && !changed && !duplicate && !invalid && total<=16000;
  const blocked=new Map(draft.unsupported.map(x=>[x.place,reason[x.reason]||x.reason]));
  const cancel=()=>{if(!e.working)void run(()=>e.cancel());};
  // Keep the existing frame mounted. Page images remain inside the editor origin.
  if (pageView && pages) return <div className="form-return">
    <span>온편집 미리보기 · 아직 적용되지 않았습니다.</span>
    <button type="button" className="primary" autoFocus onClick={()=>setPages(false)}>작성안 검토로 돌아가기</button>
  </div>;
  return <Modal title="서식 작성안 검토" variant="doc-review form-review" close={cancel}>
    <div className="panel-body" ref={panel}>
      <div className="doc-meta">
        <b>선택 {picked.length}건 · 제외 {excluded}건{keep.summary && " · "+keep.summary}</b>
        <span>{changed||expired ? "다시 미리보기 필요" : layout ? "사본 조판 "+layout.beforePages+"쪽 → "+layout.afterPages+"쪽":"적용 전"}</span>
      </div>
      {failure && <div className="form-failure" role="alert">
        <strong>{changed && "직전 미리보기 · "}{failure.message}</strong>
        {!noEdits && <>
          {failure.targets.length===0 && <p>편집기가 원인이 된 항목을 특정하지 않았습니다.</p>}
          {failure.batch && <p>함께 검토할 범위입니다. 특정 셀이 원인으로 확인되지는 않았습니다.</p>}
          {failure.targets.map(t=>{
            const ref=values.find(v=>(v.to??v.ref)===t)?.ref;
            return <button className="form-locate" type="button" key={t} onClick={()=>{
              const row=panel.current?.querySelector<HTMLElement>('[data-field="'+ref+'"]');
              row?.scrollIntoView({block:"center"});
              (row?.querySelector<HTMLTextAreaElement>('textarea:enabled') ??
                row?.querySelector<HTMLInputElement>('input[type=checkbox]'))?.focus({preventScroll:true});
            }}>{failure.batch?"관련":"오류"} {t} · {draft.choices.find(x=>x.ref===t)?.place}</button>;
          })}
          {failure.hint && <p>{failure.hint}</p>}
          <p>아직 반영된 항목이 없습니다. 작성값을 고치거나 선택을 해제한 뒤 다시 미리보기로 확인하세요.</p>
        </>}
      </div>}
      {pageView && <button className="secondary form-view" type="button" disabled={e.working}
        onClick={()=>setPages(true)}>온편집에서 작성 전후 보기</button>}
      <p className="form-guide">{e.displayLabel} · 승인한 항목만 한 번에 반영합니다. 근거와 검토 메모는 문서에 들어가지 않습니다.</p>
      {!changed && layout && (layout.status==="warning" || layout.warnings.length>0) &&
        <p className="form-warning">조판 주의 · {layout.warnings.map(w=>reason[w]||w).join(" · ")}</p>}
      {draft.holds.length>0 && <div className="form-holds">
        <b>원문 유지</b>
        {draft.holds.map(x=><p key={x.place}><b>{blocked.get(x.place)||category[x.category||""]||"확인 필요"}</b>
          {" · "}{x.ref} {x.place} — {x.reason}</p>)}
        {keep.pending>0 && <p>보류 항목은 필요한 자료나 정정 내용을 대화에서 알려 준 뒤 서식을 다시 읽어 주세요.</p>}
      </div>}
      {draft.items.map((entry,i)=>{
        const row=edits[i];
        const amended=entry.value!==row.value || row.to!==row.ref;
        const dest=draft.choices.find(c=>c.ref===row.to)!;
        const implicated=failure?.targets.includes(row.to) && !changed;
        const posted=values.findIndex(v=>v.ref===row.ref);
        const table=!changed && posted>=0 && layout?.tables?.find(t=>t.targetId===draft.request?.edits[posted]?.targetId);
        return <section key={row.ref} data-field={row.ref} className={"form-item"+(row.enabled?"":" excluded")+(implicated?" issue":"")}>
          <label className="form-target">
            <input type="checkbox" checked={row.enabled} disabled={e.working}
              onChange={ev=>update(row.ref,{enabled:ev.target.checked})}/>
            {dest.place}
          </label>
          <div className="form-row-state">{row.to} · {row.enabled?"선택됨":"제외 · 원문 유지"}
            {implicated && (failure?.batch?" · 관련 범위":" · 미리보기 오류")}</div>
          {table && <LayoutInfo table={table}/>}
          {row.to===row.ref && entry.context.length>0 && <details><summary>주변 원문 · {entry.context[0].slice(0,54)}</summary>
            {entry.context.map((x,j)=><div key={j}>{x}</div>)}
          </details>}
          <div className="form-original"><span>기존</span><span>{dest.before || "빈 셀"}</span>
            <label className="form-move">위치 변경
              <select aria-label={entry.place+" 위치 변경"} value={row.to}
                onChange={ev=>update(row.ref,{to:ev.target.value})} disabled={e.working||!row.enabled}>
                {draft.choices.map(x=><option key={x.ref} value={x.ref}>{x.place} · {x.before.slice(0,42)||"빈 셀"}</option>)}
              </select>
            </label>
          </div>
          <textarea rows={Math.max(1,Math.min(5,Math.ceil(row.value.length/46)))}
            aria-label={entry.place+" 작성값"} disabled={!row.enabled||e.working} value={row.value}
            onChange={ev=>update(row.ref,{value:ev.target.value})}/>
          {amended && <small>위치 또는 값을 직접 수정했습니다. 아래 근거는 최초 작성안에 연결됩니다.</small>}
          <div className="form-sources">
            {entry.evidence.map(x=>x.ref.startsWith("S")?
              <button type="button" key={x.ref} onClick={()=>source(turn,Number(x.ref.slice(1)))}>
                [{x.ref}] {x.title} · {x.location==="file"?"자료 전체":x.location}
              </button>:<span key={x.ref}>{x.title}{x.location && " · "+x.location}</span>)}
            {entry.calculation && <span>계산식 {entry.calculation}</span>}
          </div>
        </section>;
      })}
      {draft.unsupported.length>0 && <details className="form-unsupported">
        <summary>자동 편집 미지원 {draft.unsupported.length}곳 · 전체 조회 범위</summary>
        <p>제목과 인쇄된 안내도 포함합니다. 필요한 곳은 편집기에서 직접 수정하거나 지원하는 한 문단만 다시 선택하세요.</p>
        {draft.unsupported.map(x=><p key={x.place}>{x.place} · {reason[x.reason]||x.reason}</p>)}
      </details>}
      {invalid && <p className="doc-warning">작성값은 원문과 다른 한 문단으로 입력하세요. 빈 값은 제외해 주세요.</p>}
      {total>16000 && <p className="doc-warning">한 번에 편집할 수 있는 16,000자를 넘었습니다. 선택한 항목을 확인하세요.</p>}
      {duplicate && <p className="doc-warning">같은 위치를 두 번 수정할 수 없습니다. 위치나 선택을 바꿔 주세요.</p>}
      {expired && !changed && <p className="doc-warning">미리보기 기한이 지났습니다.</p>}
      {e.invalid && <p className="doc-warning" role="alert">{e.invalid}</p>}
    </div>
    <div className="doc-foot">
      <button className="secondary" disabled={e.working} onClick={cancel}>{noEdits?"확인":"취소"}</button>
      {noEdits?null:!ready?<button className="primary" disabled={e.working||!picked.length||invalid||duplicate||total>16000||(!changed&&!!failure)}
        onClick={()=>void run(()=>e.previewForm(binding,turn,picked))}>다시 미리보기</button>:
        <button className="primary" disabled={e.working} onClick={()=>void approve()}>승인하고 일괄 적용</button>}
    </div>
  </Modal>;
}
