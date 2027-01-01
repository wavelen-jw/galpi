import {SavedReader} from "./ReadOnlyDocument";
import {RevisionText} from "./RevisionText";
import {localTime} from "./versionLabel";
import {answerView,documentBody} from "./citations";
import { editingOriginal, literalChange } from "./composeHints";
import { conversionIssue } from "./documentMarkdown";
import { documentTitle } from "./documentName";
import { useState, useRef, useEffect, useMemo } from "react";
import type { Turn } from "./chatTypes";
import type { Editor } from "./onedit";
import type { Space } from "./workspace";
import { weeklyProof, weeklyParts, type Control, type useDocumentActions } from "./documents";
import { archivedReport, planningReport, singleDocument, publicReport, REPORT_STYLE, onePageRequested, onePageReview, reportFit, reportProblem, type Report } from "./publicReport";
import { Icon, Modal } from "./ui";
import { FormReview } from "./FormReview";
import { RecoveryDetails } from "./DraftRecovery";
import { PressEditor } from "./PressEditor";
import { cellsFor, layouts, pressDraft, pressLayoutRequested } from "./pressRelease";

declare const __ONEDIT_REPORT__: boolean;

function reportPreview(turn:Turn):Report {
  const report=publicReport(turn);
  if (weeklyParts(turn)?.length) report.onePage="summary";
  return report;
}
const notes: Record<string, string> = {
  LATEX_SYMBOLS:"간단한 수식 기호를 일반 문자로 표시했습니다.",
  HEADING_PRESENTATION: "제목은 글자 크기와 굵기로 구분합니다. 자동 목차는 만들지 않습니다.",
  LITERAL_LIST_MARKERS: "목록 기호와 번호는 자동 번호 대신 글자로 표시합니다.",
  REPORT_PRESENTATION: "온편집의 기본 보고서 서식을 사용합니다.",
};
export function DocumentActions({ restore, turn, originals, latest, docs: d, disabled }: {
  restore:()=>void; latest:boolean; originals: {id:string;name:string;version:number}[];
  turn: Turn; docs: ReturnType<typeof useDocumentActions>; disabled: boolean;
}) {
  const body=useMemo(()=>documentBody(answerView(turn.answer,turn.refs).body),[turn.answer,turn.refs]);
  const issue = useMemo(()=>conversionIssue(body),[body]);
  // Saves are newest first. Anchor this answer to its first saved edition,
  // even if the user later saved a separate copy from the same turn.
  const linked = d.links.reduce<typeof d.links[number]|undefined>((first,l)=>l.turn===turn.id?l:first,undefined);
  const saved = linked?.latest ?? linked;
  const active = saved ? saved.id === d.source : d.sourceTurn === turn.id;
  // Use the delivered style for this document only. Keep the original auto
  // choice on retry and leave partial edits and mixed methods in plain chat.
  const report = __ONEDIT_REPORT__ && (planningReport(turn.receipts) || turn.receipts?.some(r => r.presentation === REPORT_STYLE || weeklyParts(turn)?.length ||
    (r.documentMode === "compose" && r.writingSkill?.selection === "auto" &&
     r.writingSkill.style === "public-report" && singleDocument(r.writingSkill))));
  const writing = turn.receipts?.find(r=>r.writingSkill && singleDocument(r.writingSkill))?.writingSkill;
  const methods = turn.receipts?.flatMap(r=>r.writingSkills || (r.writingSkill?.version ? [r.writingSkill] : [])) || [];
  const press = (writing?.style==="press" || writing?.key==="press-release") && pressLayoutRequested(turn.question,writing.selection);
  const title=useMemo(()=>documentTitle(body,d.topic,turn.question,writing?.title),[body,d.topic,turn.question,writing?.title]);
  const templates = d.current.filter(f=>f.method.startsWith("document") || methods.some(m=>singleDocument(m) && m.key===f.method))
    .map(f=>({...f,layoutMap:writing?.key?f.bindings?.[writing.key]:undefined}))
    .sort((a,b)=>Number(!!b.layoutMap)-Number(!!a.layoutMap));
  function draft() {
    const paper=pressDraft(turn);
    const choice=d.layoutSource;
    const file=choice?.turn===turn.id && templates.find(t=>t.handle===choice.handle);
    if(file && file.layout) {
      paper.layout=file.layout;
      paper.reference=file.handle;
    }
    return paper;
  }
  if (!body.trim() && !active && !saved) return null;
  if(d.lastEdit?.turn===turn.id)return d.lastEdit.label==="실행 취소됨" ? <small role="status">실행 취소됨</small> :
    <><small role="status">{d.lastEdit.label==="다시 적용됨"?"다시 적용됨":"문서에 반영했습니다"}</small><button className="to-document" disabled={disabled} onClick={()=>d.undoEdit(turn.id)}>실행 취소</button></>;
  if(d.reviewing===turn.id&&d.dismissed.has(turn.id))return <small>수정안 검토 중</small>;
  if (d.dismissed.has(turn.id) || turn.receipts?.some(r=>r.operation==="edit_discarded")) return <>
    <small>취소한 수정안 · 미적용</small>
    {d.retry===turn.id ? <button disabled={disabled} onClick={()=>void d.reopen(turn.id)}>수정안 다시 보기</button> :
      <button disabled={disabled} onClick={restore}>요청 복원 후 다시 선택</button>}
  </>;
  if (turn.receipts?.some(r=>r.documentMode==="working") &&
      (d.reviewing===turn.id || /수정|교체|정정|바[꿔꾸]|변경|고쳐|고치|추가|삭제|반영/.test(turn.question))) {
    return <small role="status">{d.reviewing===turn.id?"아직 문서에 반영되지 않았습니다.":
      d.unapplied===turn.id?"문서에 반영되지 않았습니다. 수정할 부분을 선택해 다시 요청하세요.":"이전 작업본 수정 요청 · 최신 문서에서 확인하세요."}</small>;
  }
  if (turn.receipts?.some(r=>r.documentMode==="edit")) return <small>선택 영역 수정안 · 반영 여부는 작업본에서 확인</small>;
  const pending=d.desk.find(item=>item.version && item.turn===turn.id);
  const card = !!pending || !!saved || active || d.composed === turn.id || report || press || writing?.sharedForm ||
    turn.receipts?.some(r=>r.documentMode==="compose") || methods.some(singleDocument);
  const preferred = card && !pending && !saved && !active ? templates.find(f=>f.layoutMap) : undefined;
  const copies = templates.filter(f=>f!==preferred && (f.method!=="press-release" || press)).map(f=><button key={f.handle} className="to-document template-open" disabled={disabled}
    onClick={()=>d.openTemplate(f,turn)}>{f.layoutMap?"스킬 서식으로 작성":f.method==="document-grid"?"표 빈칸과 표시 채우기":f.method==="document"?"서식에 채우기":"사본 열기"} · {f.name} v{f.version}</button>);
  const format = !active && <>
    {writing?.sharedForm && <button className="to-document template-open" disabled={disabled}
      onClick={()=>void d.open({sharedForm:true,id:turn.id,name:title,from:turn})}>공유 서식으로 작성</button>}
    {copies.length>1 ? <details className="template-picker">
      <summary>내 한/글 서식 · {copies.length}개</summary>
      {copies}
    </details> : copies}
  </>;
  if (!active && !saved && !pending) {
    const sources=originals.filter(f=>/\.hwpx?$/i.test(f.name));
    const change=latest && sources.length===1 && literalChange(turn.question);
    if (sources.length && editingOriginal(turn.question)) return <>
      {change && <button className="to-document" disabled={disabled}
        onClick={()=>d.open({...sources[0],change:{...change,turn:turn.id},openDirect:true})}>수정본 만들기 · {change.before} → {change.after}</button>}
      {sources.map(f=><button key={f.id} disabled={disabled} className="to-document"
        onClick={()=>d.open({...f,openDirect:true})}>{d.source===f.id?"편집 중 · 돌아가기":"원본 열기"} · {f.name} v{f.version}</button>)}
      <small>원본은 그대로 둡니다. {change?"적용 전 수정안을 확인하세요.":"고칠 문장을 선택하고 ‘AI로 수정’에서 수정안을 확인하세요."}</small>
    </>;
    if (!card && /(?:어느|무엇|어떤|어떻게|다시 첨부|알려)[^\n]{0,65}(?:주세요|주시겠어요|할까요|인가요|겠습니까|어떤가요)[.?!]?\s*$/.test(turn.answer) &&
      !/\n(?:#|□|○|\|)/.test(turn.answer) && turn.answer.trim().length<300) return null;
    if (!/\n(?:#|□|○|\|)/.test(body) && /첨부.{0,30}(없습니다|않았습니다|주세요)|파일.{0,30}(올려|첨부해)\s*주세요|(?:파일|문서).{0,30}(만들지 못했|생성할 수 없)/.test(body.slice(0,300))) return null;
  }
  if (d.checking && !active) return <small role="status">저장 상태 확인 중…</small>;
  if (issue && !active && !saved && !pending) return <><small>{issue}</small>{format}</>;
  if (!card)
    return (
      <>
      {d.reference?.turn===turn.id && d.reference.positions.map(p=><button key={p.ref} className="to-document"
        disabled={disabled} onClick={()=>d.locate(turn.id,p.ref)}>{p.ref} · {p.label} 찾기</button>)}
      <button
        className="to-document"
        disabled={disabled}
        title="이 답변을 새 한글 문서로 열기"
        onClick={() => void d.open({...turn,fileTitle:title,report:__ONEDIT_REPORT__ ? archivedReport(turn) : undefined,openDirect:true})}
      >
        <Icon name="file" size={16} />
        한글 문서로 열기
      </button>
      {format}</>
    );
  return (
    <>
    <button
      className="doc-card"
      disabled={disabled}
      onClick={() => (active ? d.show(true) : pending ? void d.resume(pending) : preferred ? d.openTemplate(preferred,turn) :
        void d.open(saved ? {...saved,openDirect:true} : {...turn,fileTitle:title,
          report:report ? reportPreview(turn) : undefined,press:press && !report ? draft() : undefined,openDirect:true}))}
    >
      <span className="doc-icon">
        <Icon name="file" size={21} />
      </span>
      <span>
        <b>{(active && d.editorName) || pending?.name || saved?.name || title+".hwpx"}</b>
        <small>
          {active ? "편집 중인 문서"+(saved ? " · v"+saved.version : "") : pending ? "임시본 이어서 편집" : saved ? (linked?.latest?"최신본 · v":"한글 문서 · v") + saved.version + (linked?.latest?.final?" · 확정본":"") :
            preferred ? "스킬 서식으로 작성 · "+preferred.name :
            ["제안 파일명",writing?.key==="press-release" && !press ? "" : writing?.title || (writing ? "작성 스킬" : ""), "한글 문서로 열기"].filter(Boolean).join(" · ")}
        </small>
      </span>
      <Icon name="external" size={17} />
    </button>
    {preferred && <button className="to-document" disabled={disabled} onClick={()=>void d.open({...turn,fileTitle:title,openDirect:true})}>
      연결한 서식 없이 열기</button>}
    {linked?.latest && !pending && <button className="secondary" disabled={disabled}
      onClick={()=>void d.open({...linked,openDirect:true})}>이 대화의 저장본 v{linked.version} 열기</button>}
    {format}</>
  );
}

function locationPath(spaces:Space[],name:string) {
  const names=new Map(spaces.map(s=>[s.name,s]));
  const path:string[]=[];
  while(name && names.has(name)){
    const part=names.get(name)!;
    names.delete(name);
    path.unshift(part.title||name);
    name=part.parent??"";
  }
  return path.join(" › ") || name;
}

export function Review({ d, e }: { d: Control; e: Editor }) {
  const r = e.review!;
  const recovery=r.kind==="open" ? r.plan.recovered : undefined;
  const edition=r.kind==="open" && !recovery ?
    r.plan.sourceEdition ?? d.docs.find(f=>f.id===r.plan.destination.hostVersion)?.version : undefined;
  const [reading,setReading]=useState<string>();
  const saved=recovery&&!recovery.originalName&&r.kind==="open"&&r.plan.versionBase?recovery.source:null;
  const baseVersion=saved&&d.docs.find(doc=>doc.id===saved)?.version;
  const staged=!!recovery && d.standby===e;
  const [chosen,select]=useState<{place?:string;scope?:string}>({});
  const place=recovery?.location.place??chosen.place, scope=recovery?.location.scope??chosen.scope;
  const location=place!==undefined&&scope!==undefined ? {place,scope} : undefined;
  const spaces=d.spaces??[];
  function field(key:"place"|"scope",label:string,empty:string){
    if(!recovery)return null;
    const name=recovery.location[key];
    return <label><span>{label}</span>{name!==null ? <strong>{name?locationPath(spaces,name):empty}</strong> :
      <select aria-label={label} disabled={e.working} value={chosen[key]===undefined?"":JSON.stringify(chosen[key])}
        onChange={ev=>select({...chosen,[key]:JSON.parse(ev.target.value)})}>
        <option disabled value="">선택하세요</option>
        <option value={JSON.stringify("")}>{empty}</option>
        {spaces.map(s=><option key={s.name} value={JSON.stringify(s.name)}>{locationPath(spaces,s.name)}</option>)}
      </select>}</label>;
  }
  if(r.kind==="form")return <FormReview key={r.turn} item={r} editor={e}
      approve={d.approve} run={d.work} source={d.source}/>;
  const edit = r.kind === "edit";
  const cancel = () => {
    if(recovery){
      if(!e.working){
        if(staged)d.decideRecovery(e);
        else void d.cancelRestore();
      }
      return;
    }
    if (!e.working) void d.work(async () => {
      await e.cancel();
      if (r.kind==="edit" && r.turn) d.dismissEdit(r.turn);
    });
  };
  if (r.kind==="reportDraft") return <ReportEditor key={r.report.id} report={r.report} focus={r.focus} d={d} e={e} close={cancel}/>;
  if (r.kind==="pressDraft") return <PressEditor key={r.turn} draft={r.press} templates={d.shelf.current} close={cancel} busy={e.working} error={e.invalid} mergeRejected={r.mergeRejected}
    preview={press=>void d.work(()=>e.prepare({id:r.turn,answer:r.answer,receipts:d.turn(r.turn)?.receipts,press,openDirect:true,
      fileTitle:documentTitle("# "+press.title,"",d.turn(r.turn)?.question)}))}/>;
  const report = r.kind==="create" ? r.report : undefined;
  const press = r.kind==="create" ? r.press : undefined;
  const source = r.kind==="create" ? d.turn(r.turn) : undefined;
  const fit = report && r.kind==="create" ? reportFit(r.prepared,report.markdown) : null;
  const mixed = fit?.issues.filter(i=>i.kind==="mixed").length ?? 0;
  const labels = (fit?.issues.length ?? 0) - mixed;
  const firstLong = fit?.overLimit[0];
  const focus = firstLong?.text ?? fit?.issues[0]?.text ?? fit?.overTarget[0]?.text;
  const weekly=weeklyParts(source);
  const excerpts=weeklyProof(source)?.initialExcerpts;
  const page = report && r.kind==="create" ? onePageReview(report,r.prepared.layout,e.canFitPage && !r.fitUnavailable) : null;
  const tooLong = !!weekly && r.kind==="create" && (r.prepared.layout.pageCount!==1 || page?.ok===false);
  const blocked = (!!recovery&&!location) || tooLong || (page?.ok===false && !page.allowOriginal) || (!!fit && !fit.valid) ||
    (!!(fit || press) && r.kind==="create" && r.prepared.layout.overflow !== false);
  return (
    <Modal
      title={edit ? "선택한 부분 수정" : r.kind === "open" ? (r.plan.recovered?"임시본 복원 확인":r.plan.template?"서식 사본 열기":"원본 열기 확인") : press ? "보도자료 미리보기" : report ? "공공보고서 미리보기" : "새 한글 문서 미리보기"}
      close={cancel}
      variant="doc-review"
    >
      <div className="panel-body">
        {r.kind === "create" && (
          <>
            <div className="doc-notes">{r.plan.name}</div>
            <div className="doc-meta">
              <b>{r.prepared.layout.pageCount}쪽</b>
              {report && !weekly && e.canFitPage && (report.onePage || r.prepared.layout.pageCount>1) &&
                <button className="report-action" disabled={e.working} onClick={()=>void d.work(()=>e.togglePageFit(report))}>
                  {report.onePage ? "원래 줄 간격으로 다시 보기" : "한 쪽 맞춤(줄 간격만)"}
                </button>}
              {source && !report && !press && <button className="report-action" disabled={e.working}
                onClick={()=>void d.work(()=>e.prepare({...source,press:pressDraft(source)}))}>보도자료 서식</button>}
              {press && source ? <><span>{layouts[press.layout]}</span><button className="report-action" disabled={e.working}
                 onClick={()=>void d.work(()=>e.prepare({...source,press}))}>서식·본문 수정</button></> :
                fit && report ? <button className="report-action" disabled={e.working} onClick={()=>void d.work(()=>e.editReport(report,focus))}>본문 수정</button> :
                source && __ONEDIT_REPORT__ ? <button className="report-action" disabled={e.working} onClick={()=>void d.work(()=>e.prepare({...source,report:reportPreview(source)}))}>공공보고서로 보기</button> :
                  <span>HWPX · 새 문서</span>}
            </div>
            {page && <div className={"report-page-fit"+(page.ok ? "" : " attention")} role="status">
              <b>{page.title}</b><span>{page.note}</span>
              {page.allowOriginal && !blocked && <span>본문을 줄여 다시 보거나 현재 {r.prepared.layout.pageCount}쪽 그대로 승인할 수 있습니다.</span>}
            </div>}
            {!report && onePageRequested(source?.receipts) && r.prepared.layout.pageCount>1 &&
              <p className="doc-warning" role="status">한 쪽을 요청했지만 미리보기는 {r.prepared.layout.pageCount}쪽입니다. 이 서식은 자동으로 줄 간격을 맞출 수 없습니다.</p>}
            {r.defaultAlignment && <p className="doc-warning" role="status">온편집이 지정한 열 정렬을 적용하지 못해 표를 기본 정렬로 준비했습니다. 셀 내용과 정렬을 확인한 뒤 승인하세요.</p>}
            {excerpts?.length ? <p className="doc-warning">문서 순서 {excerpts.join(", ")}번은 첫 모델 입력에 원문 전체가 들어가지 않았습니다. 요약에 필요한 일정이 빠지지 않았는지 확인하세요. 합친 문서에는 원본이 전부 들어갑니다.</p> : null}
            {weekly && <p className={tooLong ? "doc-warning" : "doc-notes"}>{tooLong ?
              "첫 장 요약은 한 쪽이어야 합니다. ‘본문 수정’에서 요약만 고친 뒤 다시 미리 보세요. 원문은 그대로 둡니다." :
              "요약을 검토한 뒤 문서를 열어 ‘요약 저장 후 합치기’를 누르세요. 원본 "+weekly.length+"개는 두 번째 쪽부터 그대로 붙습니다."}</p>}
            {press && <p className={blocked ? "doc-warning" : "doc-notes"}>{blocked ? "조판 범위를 확인할 수 없습니다. 수정한 뒤 다시 미리 보세요." :
              (press.simpleTables?"세로 병합 없이 일반 표로 작성합니다. ":"")+"보도자료의 표 배치를 사용합니다. 글꼴과 셀 너비는 온편집 기본값이며 기관 로고는 복사하지 않습니다."}</p>}
            {report && fit && <>
              <div className={"report-fit"+(!fit.valid || firstLong || r.prepared.layout.overflow!==false ? " attention":"")} role="status">
                <strong>{fit.missing ? "원문과 문단 기호가 다릅니다" : !fit.valid || r.prepared.layout.overflow == null ? "조판을 확인할 수 없습니다" : r.prepared.layout.overflow ? "본문이 영역을 벗어납니다" :
                  firstLong ? `4줄 이상 ${fit.overLimit.length}개 · 첫 항목 ${firstLong.page ? firstLong.page+"쪽 " : ""}${firstLong.count}줄` :
                  fit.threeLines ? `3줄 예외 ${fit.threeLines}개` : fit.bullets.length ? `불릿 ${fit.bullets.length}개 모두 두 줄 이내` : "확인할 불릿이 없습니다"}</strong>
                <span>항목당 두 줄 · 불가피한 경우만 세 줄 · 표 제외</span>
              </div>
              {firstLong && fit.valid && !blocked && <p className="doc-warning" role="status">
                ‘본문 수정’에서 긴 항목을 줄이거나 세부 설명을 나눈 뒤 줄 수를 다시 확인하세요. 승인하면 현재 원고 그대로 열립니다.
              </p>}
              {(!fit.valid || r.prepared.layout.overflow!==false) && <p className="doc-warning">{fit.missing ? "대제목·목록 기호와 번호를 확인하고 다시 미리 보세요." :
                "본문과 표의 배치를 확인하고 다시 미리 보세요."}</p>}
              {fit.issues.length>0 && <p className="doc-warning" role="status">
                {mixed>0 && <>□ 대제목 {mixed}개에 설명이 이어집니다. 제목과 설명이 한 문단이면 전체가 제목으로 표시됩니다. </>}
                {labels>0 && <>○ 항목 {labels}개에 굵은 괄호 소제목이 없습니다. </>}
                {blocked ? "‘본문 수정’에서 확인하세요." : "‘본문 수정’에서 확인하거나 그대로 열 수 있습니다."}
              </p>}
              <ReportNotes report={report}/>
            </>}
            {r.basic && <p className="doc-warning">온편집에서 원래 서식을 적용하지 못해 기본 서식으로 준비했습니다. {r.basic==="rows" && "표는 각 행의 열 제목과 값을 짝지어 문단으로 표시합니다. "}강조와 목록 들여쓰기가 달라집니다. 내용을 확인한 뒤 승인하세요.</p>}
            {r.quoteParagraphs>0 && <div className="doc-meta" role="status">인용 문단 {r.quoteParagraphs}개를 일반 문단으로 표시합니다.</div>}
            <div className={"draft-paper" + (r.hasTitle ? " has-title" : "")}>
              {r.prepared.blocks.map((b, i) =>
                b.kind === "paragraph" ? (
                  <p key={i} className={report && i>0 && /^[IVXLCDM]+\.\s/.test(b.text.trim()) ? "report-chapter" :
                      report && /^\s*□/.test(b.text) ? "report-task" : undefined}>
                    {b.text}
                    {report && fit?.overTarget.filter(x=>x.index===i).map(x=><button className="report-count" key={i} disabled={e.working}
                      onClick={()=>void d.work(()=>e.editReport(report,x.text))}>{x.page?`${x.page}쪽 · `:""}{x.count}줄{x.count===3 ? " 예외" : ""} · 편집</button>)}
                  </p>
                ) : "rows" in b ? (
                  <div className="table-view" key={i}>
                    <table>
                      <tbody>
                        {b.rows.map((cells, j) => (
                          <tr key={j}>
                            {cells.map((cell, k) => (
                              <td key={k}>{cell}</td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <div className="table-view" key={i}><table><tbody>
                    {cellsFor(b.grid).map((row,j)=><tr key={j}>{row.map(c=>
                      <td key={c.col} rowSpan={c.rowSpan} colSpan={c.colSpan}>{c.text}</td>)}</tr>)}
                  </tbody></table></div>
                ),
              )}
            </div>
            <div className="doc-notes">
              {r.literalRules>0 && <small>온편집에서 지원하지 않는 가로 구분선 {r.literalRules}개를 원문 기호 그대로 표시했습니다. 적용 전 위치를 확인하세요.</small>}
              <small>온편집에서 조판한 내용입니다. 글꼴과 줄바꿈은 사용 환경에 따라 달라질 수 있습니다.</small>
              {[...new Set(r.prepared.warnings)].map((w) => (
                <small key={w}>{notes[w] || w}</small>
              ))}
            </div>
          </>
        )}
        {r.kind === "open" && (
          <>
            <b className="open-name">{recovery?.originalName??r.plan.file.fileName}</b>
            <p>
              {recovery?.originalName ? "개인 복구본"+(recovery.edition?" · v"+recovery.edition+" 기준":"") :
                recovery ? "임시본" : edition ? "v"+edition : "원본"} ·{" "}
              {r.plan.file.format.toUpperCase()} · {r.plan.file.byteLength.toLocaleString()}바이트
            </p>
            {recovery ? <>
              <div className="draft-location">
                <label><span>임시 저장</span><strong>{localTime(recovery.touched)}</strong></label>
                {field("place","저장 위치","미분류")}
                {field("scope","AI 검색 범위","기본")}
              </div>
              {!location && <p className="doc-warning">저장된 설정이 없거나 해당 업무공간에 접근할 수 없습니다. 빈 항목만 다시 선택하세요.</p>}
              {recovery.originalName&&<RecoveryDetails slot={recovery.slot}/>}
              <p>{recovery.originalName?"복원 후 저장하면 원본과 별도인 새 파일이 생깁니다.":"임시본을 열어도 정식 저장본은 바뀌지 않습니다."} 실행 취소 기록은 복원되지 않습니다.</p>
              {staged&&<p>승인하면 보관한 개인 복구본으로 전환합니다. 취소하면 현재 작업본으로 돌아갑니다.</p>}
            </> :
              r.plan.mapping ? <>
                <p>답변에서 채운 항목 · {r.plan.mapping.filled.join(" · ")}</p>
                {r.plan.mapping.pending.length>0 && <p className="doc-warning">{r.plan.mapping.mapped?"원고에서 찾지 못한 항목":"표시를 그대로 둔 항목"} · {r.plan.mapping.pending.join(" · ")}</p>}
                {!!r.plan.mapping.retained?.length && <p className="doc-warning">이전 문서의 내용을 유지한 위치가 있습니다. 저장 전에 확인하세요 · {r.plan.mapping.retained.join(" · ")}</p>}
                {!!r.plan.mapping.resized && <p className="doc-warning">온편집에서 열 수 있도록 사본의 큰 그림 {r.plan.mapping.resized}개를 최대 4,096픽셀로 줄였습니다. 문서상 배치 크기는 유지됩니다.</p>}
                <p>지정한 위치만 채웠습니다. 빠진 내용과 기존 문구를 확인하세요. 저장하면 별도 문서가 됩니다.</p>
              </> : r.plan.template ? <p>등록한 HWPX의 내용을 그대로 복사합니다. 이전 문구가 남아 있는지 확인하세요.
              {r.turn && " 대화의 작성안은 왼쪽에 유지됩니다."} 처음 저장하면 원본과 분리됩니다.</p> : <p>
              온편집이 원본을 검사한 후 편집용 사본으로 엽니다.{" "}
              {r.plan.file.format === "hwp"
                ? "HWP 원본은 보존하고 HWPX로 저장합니다."
                : r.plan.versionBase ? "저장할 때 새 버전을 추가합니다." : "저장하면 별도 문서가 만들어집니다."}
            </p>}
          </>
        )}
        {r.kind === "edit" && (
          <>
            <div className="doc-meta">
              <span>{r.place ?? "선택한 부분만 변경"}</span>
              <span>
                {r.proposal.layout.beforePages}쪽 → {r.proposal.layout.afterPages}쪽
              </span>
            </div>
            <div className="edit-compare">
              <strong>{e.displayLabel} · 아직 문서에 반영되지 않았습니다.</strong><h3>수정 전</h3>
              <p><RevisionText before={r.proposal.before} after={r.proposal.after} side="before"/></p>
            </div>
            <div className="edit-compare after">
              <h3>수정 후</h3>
              <p><RevisionText before={r.proposal.before} after={r.proposal.after} side="after"/></p>
            </div>
            {r.proposal.layout.overflow && <p className="doc-warning">내용이 영역을 벗어날 수 있습니다.</p>}
          </>
        )}
        {!edit && e.name && (
          <p>현재 편집기를 새 문서로 전환합니다. 저장된 이전 버전은 업무공간에 그대로 남습니다.</p>
        )}
        {e.invalid && (
          <div className="doc-warning" role="alert">
            {e.invalid}
          </div>
        )}
      </div>
      <div className="doc-foot">
        <button className="secondary" disabled={e.working} onClick={cancel}>
          취소
        </button>
        {saved&&<button className="secondary" disabled={e.working} onClick={()=>setReading(saved)}>저장본{baseVersion?"(v"+baseVersion+")":""} 열기</button>}
        <button className="primary" disabled={e.working || blocked} onClick={() => staged?d.decideRecovery(e,location):void d.approve(location)}>
          {edit ? "문서에 반영" : r.kind === "open" ? (r.plan.recovered?"임시본 복원":"승인하고 열기") : "승인하고 새 문서 열기"}
        </button>
      </div>
      {saved&&reading===saved&&r.kind==="open"&&<SavedReader key={saved} auth={d.auth} chat={e.chat}
        source={saved} name={r.plan.name} close={()=>{setReading(undefined);if(!staged)void d.work(()=>e.checkRecoveryExpiry());}}/>}
    </Modal>
  );
}
function ReportNotes({report}:{report:Report}) {
  return <details className="report-notes">
    <summary>채팅 원문과 분리 내역 · {report.detached.length}건 분리{report.uncertain.length ? ` · ${report.uncertain.length}건 확인` : ""}</summary>
    {report.detached.length>0 && <p>처음 본문에서 분리한 출처 표기와 작성 메모<br/>{report.detached.join(" · ")}</p>}
    {report.uncertain.length>0 && <p>처음 변환할 때 업무 코드나 본문일 수 있어 남겨 둔 표기입니다. 제출 문서와 무관한 경우 본문 수정에서 지워 주세요.<br/>{report.uncertain.join(" · ")}</p>}
    <p>저장되는 본문은 아래 미리보기와 같습니다. 원래 답변과 자료는 채팅에서 확인할 수 있습니다.</p>
    <pre>{report.answer}</pre>
  </details>;
}
function ReportEditor({report,focus,d,e,close}:{report:Report;focus?:string;d:Control;e:Editor;close:()=>void}) {
  const [text,change]=useState(report.markdown);
  const issue=reportProblem(text);
  const recheck=!!focus && report.onePage!=="summary";
  const editor=useRef<HTMLTextAreaElement>(null);
  useEffect(()=>{
    const area=editor.current;
    if (!focus || !area) return;
    // Focus a single exact paragraph. Never guess among similar or repeated lines.
    const plain=(v:string)=>v.trim().replace(/\*\*/g,"").replace(/\s+/g," ");
    const matches=[...area.value.matchAll(/[^\n]+/g)].filter(x=>plain(x[0])===plain(focus));
    if (matches.length!==1) return;
    const start=matches[0].index!;
    area.focus();
    area.setSelectionRange(start,start+matches[0][0].length);
  },[focus]);
  return <Modal title="공공보고서 본문 수정" close={close} variant="doc-review">
    <div className="panel-body">
      <p className="report-help">첫 줄은 ## 제목, 본문은 □·○·-·※ 순으로 필요한 단계만 씁니다. 항목은 소제목을 포함해 두 줄, 불가피할 때만 세 줄까지 씁니다. 항목 끝은 ‘지원 예정’, ‘검토 중’처럼 실제 상태를 살린 명사형으로 씁니다. 채팅 원문은 그대로 유지됩니다.</p>
      <textarea ref={editor} className="report-editor" aria-label="제출용 GFM 본문" value={text}
        readOnly={e.working} onChange={ev=>change(ev.target.value)} spellCheck={false}/>
      {(issue || e.invalid) && <p role="alert" className="doc-warning">{issue || e.invalid}</p>}
      <ReportNotes report={report}/>
    </div>
    <div className="doc-foot">
      <button className="secondary" disabled={e.working} onClick={close}>취소</button>
      <button className="primary" disabled={e.working || !!issue}
        onClick={()=>void d.work(()=>e.prepare({id:report.id,answer:report.answer,refs:d.turn(report.id)?.refs,report:{...report,markdown:text.trim()},openDirect:!recheck}))}>{recheck ? "줄 수 다시 확인" : "한글 문서 열기"}</button>
    </div>
  </Modal>;
}
