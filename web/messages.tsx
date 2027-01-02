import {RevisionText} from "./RevisionText";
import {SpeechTime} from "./SpeechTime";
import {CollectionCard,proposal,type CollectionCards} from "./CollectionCard";
import {appendNote,NoteReview} from "./WorkspaceNote";
import type {TeamClient} from "./Teams";
import { answerNotices, attachmentNotice } from "./attachmentNotice";
import { deferredModule } from "./deferred";
import { memo, useEffect, useMemo, useRef, useState } from "react";
import { continuationParts, combinedAnswer, answerView, citedNumbers, displayCitations, reportCopy, uncitedFiles } from "./citations";
import { planningReport, editorMarkdown } from "./publicReport";
import { fencedMarkdown, referenceMarkdown, reportParagraphs } from "./referenceMarkdown";
import { Brand, Icon, Modal, useAction } from "./ui";
import type { Doc, Turn } from "./chatTypes";
import { DocumentActions, type useDocumentActions } from "./documents";
import { SERVICE_SHORT_NAME } from "./serviceName";
import { policyFormatNotice, responseNotice } from "./turnStream";

import { sourceLocation } from "./citationDisplay";
export { sourceLocation };

// Many paragraphs can belong to one article. Prefer the actual cited block
// and distinguish a title-only search from the text of the law.
function legalReferences(refs:Turn["refs"], cited:ReadonlySet<number>){
  const groups=new Map<string,number>();
  refs.forEach((ref,i)=>{
    if(!ref.article && !ref.legalKind && !(ref.location==="web" && (ref.url||ref.source).startsWith("https://www.law.go.kr/")))return;
    const key=JSON.stringify([ref.source,ref.article,ref.legalKind]);
    const old=groups.get(key);
    if(old===undefined || (!cited.has(old+1)&&cited.has(i+1)))groups.set(key,i);
  });
  return [...groups.values()];
}

function referenceLabel(ref: Turn["refs"][number], doc?:Doc) {
  if (ref.source.startsWith("T")) return ref.location.startsWith("answer") ? "이전 AI 답변" : ref.location.startsWith("question") ? "사용자 발언" : ref.title;
  if (ref.source.startsWith("M")) return ref.title;
  if (ref.source.startsWith("C.")) return ref.title+(ref.version ? " · 버전 "+ref.version : "");
  return ref.title + (doc ? " · v"+doc.version+(doc.final||doc.confirmed===doc.id?" · 확정본":"") : "") + (ref.location==="file" || ref.location==="web" ? "" : " · " + sourceLocation(ref.location));
}

// These are the two inputs the user can check. They never change the
// model's own citations, the copied Markdown or the exported document.
function SourceComparison({turn, source}: Pick<Props, "turn" | "source">) {
  const receipt = turn.receipts?.at(-1);
  const pair = receipt?.sourceComparison;
  if (!pair || turn.status !== "completed" || !receipt?.contextReferences?.includes(pair.original)) return null;
  const original = turn.refs[pair.original - 1];
  const correction = turn.refs[pair.correction - 1];
  if (!original?.source.startsWith("D") || !correction?.source.startsWith("T")
      || correction.source !== turn.parent || !/^question(?::0-\d+)?$/.test(correction.location)) return null;
  const location = sourceLocation(original.location);
  return <div className="source-comparison" role="group" aria-label="원문 대조">
    <small>원문 대조</small>
    <button type="button" className="ref" data-source-kind="original" data-reference={pair.original}
      title={original.title + " · " + location} onClick={()=>source(pair.original - 1)}>
      <Icon name="file" size={15}/><span>원본 · {location}</span>
    </button>
    <button type="button" className="ref" data-source-kind="correction" data-reference={pair.correction}
      onClick={()=>source(pair.correction - 1)}>
      <Icon name="chat" size={15}/>내 수정 요청
    </button>
  </div>;
}

const statusText: Record<string, string> = {
  failed: "실행 실패",
  incomplete: "일부만 생성됨",
  cancelled: "작성 중지",
  interrupted: "작성이 중단됐습니다",
  running: "서버에서 답변 작성 중",
  reference_missing: "제공된 기록에 답변 없음",
};

// Don't reparse an entire transcript on every keystroke or streaming delta.
const markdown=deferredModule(()=>import("./MarkdownBody"));
export function warmMarkdown() {
  void markdown.preload();
}
function PlainBody({text}:{text:string}) {
  return <div className="markdown" dir="auto" style={{whiteSpace:"pre-wrap"}}>{text}</div>;
}
export const Body = memo(function Body({text,source,refs,labels}:{text:string;labels?:number[];source?:(i:number)=>void;refs?:Turn["refs"]}) {
  const Formatted = markdown.useModule()?.default ?? PlainBody;
  return text ? <Formatted labels={labels} text={text} source={source} refs={refs}/> : null;
});

type Props = {
  earlier: boolean;
  combined?: Turn[];
  openSource: TranscriptProps["source"];
  studio?: boolean;
  offline?: boolean;
  noteClient?:TeamClient;
  noteReview?:{turn:string;revision:string};
  collection?:{card?:React.ReactNode;historical:boolean};
  documentActions?: React.ReactNode;
  memories?: (imported?:boolean) => void;
  importLabels?: ReadonlyMap<string,string>;
  turn: Turn; index: number; files: ReadonlyMap<string,Doc>; readOnly: boolean; archiveFiles: boolean; author: string;
  copied: "original" | "report" | null; blocked: boolean;
  download: (doc: Pick<Doc, "id" | "name">, archive?: boolean) => void;
  source: (n: number) => void; showText: (value: string) => void;
  restoreDraft: (text: string) => boolean;
  save: (answer: string, name?:string) => void; copy: (answer: string, report?:boolean) => void; latest:boolean; repeat: (regen: boolean|"continue") => void;
};

type TranscriptProps = Pick<Props,"studio"|"offline"|"noteReview"|"noteClient"|"files"|"download"|"save"|"restoreDraft"|"showText"|"blocked"|"readOnly"|"archiveFiles"> & {
  turns: Turn[];
  spotlight?: Turn;
  gap?: React.ReactNode;
  label: string;
  works?:(draft:import("./WorksDesk").WorksDraft,ids:string[])=>void;
  collectionCards?:CollectionCards;
  documents?: ReturnType<typeof useDocumentActions>;
  copied: {id:string;report:boolean} | null;
  web: boolean;
  personal: boolean;
  memories: NonNullable<Props["memories"]>;
  importLabels?: Props["importLabels"];
  copy: (id: string, answer: string, report?:boolean) => void;
  source: (turn: Turn, index: number) => void;
  repeat: (turn: Turn, regenerate: boolean|"continue") => void;
};

// Stream chunks and composer keystrokes should update the active message
// without traversing the entire saved thread or losing current callbacks.
export function Transcript(p: TranscriptProps) {
  return <SavedMessages {...p} download={useAction(p.download)} save={useAction(p.save)}
    restoreDraft={useAction(p.restoreDraft)} showText={useAction(p.showText)} memories={useAction(p.memories)} copy={useAction(p.copy)}
    source={useAction(p.source)} repeat={useAction(p.repeat)}/>;
}

// Opening an original refreshes file metadata. Keep the citation button
// mounted so the nested dialog can return keyboard focus to the same link.
const Combined = memo(function Combined({parts,open,show}:{parts:Turn[];open:TranscriptProps["source"];show:(value:boolean)=>void}) {
  const {body,targets,broken}=combinedAnswer(parts);
  return <Modal title="이어 쓴 답변 전체 보기" variant="evidence" close={()=>show(false)}>
    <div className="panel-body">
      {!!targets.length && <p>같은 번호가 다른 자료를 가리키면 새 번호를 붙입니다. 번호를 눌러 원문을 확인하세요.</p>}
      {broken && <p role="status">일부 출처 번호를 원래 답변의 자료와 연결할 수 없습니다.</p>}
      <Body text={answerNotices(body)} labels={targets.map(t=>t.label)}
        source={i=>open(targets[i].turn,targets[i].index)}/>
    </div>
  </Modal>;
}, (a,b)=>a.open===b.open && a.show===b.show && a.parts.length===b.parts.length &&
  a.parts.every((turn,i)=>turn===b.parts[i]));

const SavedMessages = memo(function SavedMessages(p: TranscriptProps) {
  const latest=new Map<string,Turn>();
  if(p.collectionCards)for(const turn of p.turns){
    const plan=proposal(turn);
    if(plan)latest.set(plan.requestId,turn);
  }
  function card(t:Turn){
    const draft=t.receipts?.at(-1)?.worksPlan;
    if(draft&&p.works&&!p.readOnly)return {historical:false,card:<button className="secondary" disabled={p.blocked}
      onClick={()=>p.works?.(draft,t.attachments)}>네이버웍스에서 확인</button>};
    const plan=proposal(t);
    if(!p.collectionCards||!plan)return;
    if(latest.get(plan.requestId)!==t)return {historical:true};
    return {
      historical:!!p.collectionCards.jobs?.has(plan.requestId),
      card:<CollectionCard cards={p.collectionCards} plan={plan} turn={t} files={p.files} disabled={p.blocked}/>
    };
  }
  const retried=new Set(p.turns.flatMap(t=>t.status==="completed"&&t.receipts?.[0]?.retryOf?[t.receipts[0].retryOf]:[]));
  const item=(t:Turn,index:number)=>{
    const message=<Message key={t.id} turn={t} latest={index===p.turns.length-1} noteReview={p.noteReview} noteClient={p.noteClient} index={index} files={p.files}
    openSource={p.source} combined={p.readOnly ? undefined : continuationParts(p.turns,index)}
    earlier={!p.readOnly && index < p.turns.length - 12 && typeof IntersectionObserver !== "undefined"}
    studio={p.studio} offline={p.offline} author={p.readOnly ? p.label : SERVICE_SHORT_NAME}
    memories={p.personal ? p.memories : undefined} readOnly={p.readOnly} archiveFiles={p.archiveFiles}
    importLabels={p.personal ? p.importLabels : undefined}
    copied={p.copied?.id===t.id?(p.copied.report?"report":"original"):null} blocked={p.blocked}
    collection={card(t)}
    documentActions={p.documents && t.status==="completed" && !!t.answer &&
      <DocumentActions restore={()=>p.repeat(t,false)} latest={index===p.turns.length-1} originals={t.attachments.flatMap(id=>p.files.get(id)??[])} turn={t} docs={p.documents} disabled={p.blocked || p.web}/>}
    restoreDraft={p.restoreDraft} download={p.download} source={i=>p.source(t,i)} showText={p.showText}
    save={p.save} copy={(answer,report)=>p.copy(t.id,answer,report)} repeat={regen=>p.repeat(t,regen)}/>;
    return t.status==="cancelled"&&retried.has(t.id)&&index>=0?
      <details key={t.id} className="past-stop"><summary>재생성 전 중지한 답변 보기</summary>{message}</details>:message;
  };
  return <>{p.spotlight && item(p.spotlight,-1)}{p.gap}{p.turns.map(item)}</>;
});

function Message(p: Props) {
  const [combined,setCombined]=useState(false);
  // Leave the full text and turn anchor in the DOM for Find and source links.
  // Parse older GFM just once, as the user approaches it.
  const box = useRef<HTMLElement>(null);
  const [ready, setReady] = useState(!p.earlier);
  useEffect(() => {
    if (!box.current || ready || !p.earlier) return;
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry=>entry.isIntersecting)) setReady(true);
    }, {root:box.current.closest(".transcript"), rootMargin:"1000px 0px"});
    observer.observe(box.current);
    return () => observer.disconnect();
  }, [ready,p.earlier]);
  const full=ready || !p.earlier;
  const openSource=useAction(p.source);
  const t = p.turn;
  // Studio results keep source links and document actions, including on older mixed threads.
  const canRepeat = !p.readOnly && !p.studio && !t.receipts?.some(r=>
    (r.writingSkill ?? r.requestedWriting)?.kind==="studio");
  const [selection,select]=useState("");
  const [draftOpen,openDraft]=useState(false);

  const [noteStatus,notify]=useState("");
  function selectedText(){
    if(!p.noteClient||!t.workspace)return;
    const sel=window.getSelection(),body=box.current?.querySelector(".markdown");
    select(sel&&body?.contains(sel.anchorNode)&&body.contains(sel.focusNode)?sel.toString().trim():"");
    notify("");
  }
  const formatFailure = (t.status==="incomplete" || t.status==="failed") && t.receipts?.find(r=>r.operation==="policy_format" && r.result!=="completed");
  const context = new Set(t.receipts?.flatMap(r=>r.contextReferences??[]));
  const delivered=new Set(t.receipts?.flatMap(r=>r.memoryReferences??[]));
  for(const index of delivered)context.delete(index);
  const imports=!p.readOnly&&p.importLabels&&t.status==="completed"?Array.from(delivered).flatMap(n=>{
    const ref=t.refs[n-1];
    const label=ref?.location==="record"&&p.importLabels?.get(ref.source);
    return label?[{n,label}]:[];
  }):[];
  const methods = t.receipts?.flatMap(r=>r.writingSkills ?? (r.writingSkill ? [r.writingSkill] : []));
  const autoSkills = methods?.filter(m=>m.kind==="personal" && m.selection==="auto").map(m=>m.title);
  const limit = t.receipts?.find(r=>r.currentOnly || r.sourceLimit);
  const gaps = t.receipts?.flatMap(r => r.attachmentGaps ?? []);
  const changes = t.receipts?.flatMap(r => r.memoryActions ?? []);
  const {original, answer, clean, editorCopy, preview, display, cited, broken} = useMemo(() => {
    const original=referenceMarkdown(t.answer);
    const {body:answer,broken} = answerView(original, t.refs);
    const report = planningReport(t.receipts);
    const fenced = fencedMarkdown(answer);
    const clean=reportCopy(answerNotices(displayCitations(fenced??answer,t.refs)),t.refs);
    const preview = report ? reportParagraphs(fenced ?? answer) : fenced;
    let invalid=false;
    const display = answerNotices(displayCitations(preview ?? answer, t.refs, ()=>{invalid=true;}));
    return {original, answer, clean, editorCopy:editorMarkdown(fenced ?? answer,t.refs,report), preview, display, broken:broken||invalid, cited: citedNumbers(display, t.refs)};
  }, [t.answer,t.refs,t.receipts]);
  const response=full ? <Body text={display} source={p.readOnly?undefined:openSource} refs={t.refs}/> : <PlainBody text={display}/>;
  const congestion=t.receipts?.find(r=>r.operation==="provider_rate_limit");
  const stopped=t.receipts?.find(r=>r.operation==="cancelled" || r.operation==="cancel_reason" || r.operation==="provider_error")?.error;
  const regulations=useMemo(()=>!p.readOnly && t.status==="completed" ? legalReferences(t.refs,cited) : [],[p.readOnly,t.status,t.refs,cited]);
  const referenceButton=(r:Turn["refs"][number],i:number)=>
    <button className="ref" key={i} title={r.title + " · " + sourceLocation(r.location)} onClick={()=>p.source(i)}>
      <strong>S{i+1}</strong><span> · {referenceLabel(r,p.files.get(r.source))}</span>
    </button>;
  const groups=new Map<string,number[]>();
  t.refs.forEach((r,i)=>{
    const citedHere=cited.has(i+1);
    if(p.readOnly ? !citedHere||(!r.excerpt&&r.location!=="web") :
      !citedHere && (!t.initialDraft || context.has(i+1) || r.location==="unavailable" ||
        !(r.source.startsWith("D")||r.source.startsWith("T")||r.legalKind||r.article)))return;
    const key=r.source.startsWith("D")?r.source:"#"+i;
    const entries=groups.get(key);
    if(entries)entries.push(i);else groups.set(key,[i]);
  });
  const references=Array.from(groups,([key,indices])=>{
    if(indices.length===1){
      const i=indices[0];
      return <div key={key}>{!cited.has(i+1)&&<small>작성 참고 · 인용 없음</small>}{referenceButton(t.refs[i],i)}</div>;
    }
    const file=p.files.get(key);
    return <div key={key}><b>{file?file.name+" · v"+file.version:t.refs[indices[0]].title}</b>
      {indices.map(i=><button key={i} className="ref" onClick={()=>p.source(i)}>
        <strong>S{i+1}</strong> · {sourceLocation(t.refs[i].location)}{!cited.has(i+1)&&" · 작성 참고 (인용 없음)"}
      </button>)}</div>;
  });
  const previous=t.refs.flatMap((r,i)=>context.has(i+1)&&!cited.has(i+1)&&r.location!=="web"?[referenceButton(r,i)]:[]);
  const webSources=t.refs.flatMap((r,i)=>r.location==="web" && !cited.has(i+1) && !groups.has("#"+i) ? [referenceButton(r,i)] : []);
  const missingFiles=!p.readOnly && t.status==="completed" ? uncitedFiles(t.attachments,t.refs,cited).filter(i=>!groups.has(t.refs[i].source)) : [];
  const uncited=!p.readOnly && t.status==="completed" ? t.refs.flatMap((r,i)=>
    r.source.startsWith("C.") && r.source.split(".")[3]?.split("~")[0]===t.id && !cited.has(i+1)
      ? [referenceButton(r,i)] : []) : [];
  return (
    <article onMouseUp={selectedText} onKeyUp={selectedText} onTouchEnd={selectedText} id={t.id} ref={box} onFocusCapture={full ? undefined : ()=>setReady(true)}>
      <div className="from-user">
        {p.readOnly && <small>{p.index + 1}번째 질문</small>}
        {limit && <small>자료 범위 · {limit.currentOnly ? "이번 질문과 첨부만" :
          limit.sourceLimit==="conversation" ? "이 대화만" : "지정한 파일만"}</small>}
        {t.receipts?.[0]?.retryOf ? <details className="retry-question">
          <summary>{t.status==="completed"?"같은 질문으로 다시 받은 답변":"같은 질문으로 다시 요청"} · 질문 보기</summary>
          <Question text={t.question}/>
        </details> : <Question text={t.question}/>}
        {p.archiveFiles && t.archive_files?.map(file => (
          <div className="archive-attachment" key={file.id}>
            <a className="document" href={"/api/demo/archive/files/" + encodeURIComponent(file.id)}
              download={file.name} title="원본 다운로드" onClick={e => {
                if (e.metaKey || e.ctrlKey || e.altKey || e.shiftKey) return;
                e.preventDefault();
                p.download(file, true);
              }}>
              <Icon name="file" size={17}/>{file.name}<Icon name="download" size={16}/>
            </a>
            <small>{file.provenance}</small>
          </div>
        ))}
        {t.attachments.map(id => {
          const doc = p.files.get(id);
          return doc && <button key={id} className="document" aria-label={doc.name + " · 원본 다운로드"}
              title="원본 다운로드" onClick={() => p.download(doc)}>
            <Icon name="file" size={17}/>{doc.name} · {doc.workspace || "기본"} · v{doc.version}<Icon name="download" size={16}/>
          </button>;
        })}
        {canRepeat && <button className="edit-question icon-btn" title="이 질문을 현재 대화에서 다시 쓰기" aria-label="질문 다시 쓰기"
          disabled={p.blocked} onClick={() => p.repeat(false)}><Icon name="pen" size={16}/></button>}
      </div>
      <div className="author"><Brand size={22}/>{p.author}
        {t.receipts?.some(r=>r.operation==="policy_format" && r.result==="completed" &&
          r.editor==="google/gemma-4-31b-it") && <small> · Gemma 4 편집</small>}
      </div>
      <SpeechTime turn={t}/>
      {!p.readOnly&&t.initialDraft&&t.status==="completed"&&t.initialDraft!==t.answer&&
        <button className="ref" onClick={()=>openDraft(true)}>최초 원고와 비교 · 조문, 수치와 조건 확인</button>}
      {!p.readOnly&&t.initialDraft&&formatFailure&&<button className="ref" disabled={p.blocked}
        onClick={()=>p.restoreDraft(t.initialDraft!+"\n\n")}>최초 원고로 이어쓰기</button>}
      {!p.collection?.historical&&response}
      {p.collection?.card}
      {p.collection?.historical&&<details className="collection-original">
        <summary>요청 당시 AI 답변</summary>{response}
      </details>}
      {congestion && <small role="status">모델 요청 한도로 중단됐습니다. {congestion.retryAfter ? "당시 권장 대기 시간 "+Math.ceil(congestion.retryAfter)+"초. " : ""}다시 요청할 수 있습니다.</small>}
      {(!congestion || formatFailure) && t.status !== "completed" && <span className="notice" role={t.status==="running" ? "status" : undefined}>{formatFailure ? policyFormatNotice(formatFailure.error,t) : stopped && stopped!=="stopped" ? responseNotice(stopped) : statusText[t.status] ?? t.status}</span>}
      {!!t.refs.length&&<ol className="print-references" aria-label="참고한 자료">
        {t.refs.map((r,i)=><li key={i}>[S{i+1}] {referenceLabel(r,p.files.get(r.source))}</li>)}
      </ol>}
      <div className="references">
        {!p.readOnly && <SourceComparison turn={t} source={p.source}/>}
        {p.memories && t.status === "completed" && !!changes?.length &&
          <button className="ref" type="button" onClick={()=>p.memories?.()}>
            {changes.length === 1 && t.receipts?.some(r=>r.memoryReason==="repeated_preference")
              ? "반복한 작성 방식 기억됨"
              : changes.length === 1 ? {save:"기억 저장됨",update:"기억 정정됨",forget:"기억 삭제됨"}[changes[0]]
              : "기억 " + changes.length + "건 변경됨"} · 관리
          </button>}
        {!p.readOnly && t.status==="completed" && !!autoSkills?.length &&
          <small>자동 선택한 스킬 · {autoSkills.join(", ")}</small>}
        {!p.readOnly && t.status==="completed" && methods?.map((m,i)=>m.connectionUse &&
          <small key={i}>{m.connectionUse.used ?
            "연결 자료 사용 · "+m.connectionUse.name+" · 버전 "+m.connectionUse.version :
            "선택 자료원 미조회 · "+m.title}</small>)}
        {!!regulations.length && <details className="context-sources legal-sources">
            <summary>관련 규정·예시 더 보기</summary>
            {regulations.map(i=>{
              const r=t.refs[i];
              const label=r.legalKind==="index"?"법령 목록만 조회 · 조문 미확인":cited.has(i+1)?"답변에서 인용":"참고 자료";
              return <button className="ref" key={i} onClick={()=>p.source(i)}>
                <span>S{i+1} · {r.title}{r.article&&!r.title.endsWith(r.article)?" · "+r.article:""}</span><small>{label}</small>
              </button>;
            })}
          </details>}
        {!p.readOnly && !!gaps?.length && <details className="context-sources">
          <summary>첨부 {gaps.length}개에 전달되지 않은 원문 또는 추출 제한이 있습니다</summary>
          {gaps.map(g => <div key={g.source}>
            <strong>{p.files.get(g.source)?.name ?? "첨부파일"} · {g.version}판</strong>
            {g.total ? " · 본문 "+g.provided+"/"+g.total+"개 구간 전달" : " · 추출된 본문 없음"}
            {g.status!=="extracted" && <div>{attachmentNotice(p.files.get(g.source)) || "일부 내용은 원본에서 확인하세요."}</div>}
            {!!g.missing.length && <div>미전달 구간 예시 {g.missing.map(([a,b])=>a===b?a:a+"–"+b).join(", ")}</div>}
          </div>)}
        </details>}
        {!!imports.length && <details className="context-sources memory-sources">
          <summary>가져온 기억 {imports.length}개 전달됨</summary>
          <small>답변을 작성할 때 AI에 제공한 기억입니다. 답변에 반영된 내용은 다를 수 있습니다.</small>
          {imports.map(({n,label})=><button className="ref" key={n} onClick={()=>p.source(n-1)}>
            <strong>S{n}</strong> · {label}
          </button>)}
          <button className="ref" onClick={()=>p.memories?.(true)}>가져온 기억 관리</button>
        </details>}
        {broken && <small>일부 출처 표시를 연결하지 못했습니다. 해당 내용의 근거를 확인하세요.</small>}
        {p.readOnly ? <>{references}{!!webSources.length&&<details className="context-sources">
          <summary>그 밖의 웹 검색 자료 {webSources.length}곳</summary>{webSources}</details>}</> :
          !!(references.length||previous.length||webSources.length)&&<details className="context-sources source-group">
            <summary>참고한 자료 ({references.length+previous.length+webSources.length})</summary>
            {!!cited.size&&<b>인용 근거 {cited.size}곳</b>}
            {references}
            {!!previous.length&&<><b>자동으로 전달된 이전 자료 · 답변에 인용되지 않음</b>{previous}</>}
            {!!webSources.length&&<><b>그 밖의 웹 검색 자료 {webSources.length}곳</b>{webSources}</>}
          </details>}
        {!!missingFiles.length && <div className="context-sources attachment-originals">
          <small>답변에 출처 번호가 없는 첨부 파일 · 원문 확인</small>
          {missingFiles.map(i=>referenceButton(t.refs[i],i))}
        </div>}
        {!!uncited.length && <details className="context-sources">
          <summary>답변에 인용되지 않은 선택 자료 · {uncited.length}건</summary>
          {uncited}
        </details>}
      </div>
      {full ? <div className="actions">
        {answer && <>
          <button aria-label={p.copied?"복사됨":"복사"} className={p.copied?"copy-success":undefined}
            onClick={()=>clean.trim()?p.copy(clean,true):p.copy(original)}
            title="출처 번호를 제외하고 표와 강조를 유지합니다. 일반 텍스트에서는 표를 탭으로 구분합니다.">
            <Icon name={p.copied?"check":"copy"} size={17}/>{p.copied?"복사됨":"복사"}
          </button>
          {t.status==="completed"&&p.noteReview?.turn===t.id&&t.workspace&&p.noteClient&&
            <NoteReview client={p.noteClient} space={t.workspace} revision={p.noteReview.revision} text={clean}/>}
          {selection&&t.workspace&&p.noteClient&&<button onMouseUp={e=>e.stopPropagation()} onClick={async()=>{
            if(noteStatus==="추가 중…")return;
            notify("추가 중…");
            try{
              if(await appendNote(p.noteClient!,t.workspace!,selection)){
                notify("업무 메모에 추가했습니다.");select("");
              }else notify("");
            }catch(e){notify(e instanceof Error?e.message:"메모를 확인해 주세요.");}
          }}>업무 메모에 추가</button>}
          {noteStatus&&<small role="status">{noteStatus}</small>}
          {editorCopy!==original && editorCopy.trim() && <>
            <button onClick={()=>p.save(editorCopy,"온편집용.md")} title="출처 번호를 제외한 온편집 가져오기용 파일">온편집용 텍스트(.md)</button>
          </>}
          {t.status==="completed"&&<button onClick={event=>{
            const article=event.currentTarget.closest("article");
            if(!article)return;
            const reset=()=>article.classList.remove("print-answer");
            article.classList.add("print-answer");
            window.addEventListener("afterprint",reset,{once:true});
            window.print();
          }}>이 답변 인쇄</button>}
          <button title="마크다운 원문 다운로드" aria-label="텍스트 저장(.md)" onClick={() => p.save(original)}>
            <Icon name="download" size={18}/> 텍스트 저장(.md)
          </button>
        </>}
        {p.combined && <button onClick={()=>setCombined(true)}>이어 쓴 답변 전체 보기</button>}
        {canRepeat && !p.offline && p.latest && t.status==="interrupted" && t.answer && t.receipts?.some(r=>r.operation==="partial_answer") &&
          <button disabled={p.blocked} title="저장된 부분 다음부터 새 요청으로 작성" onClick={()=>p.repeat("continue")}>이어서 작성</button>}
        {canRepeat && !p.offline && t.status!=="completed" && <button title="이 대화에서 다시 답변 받기" aria-label="재생성" disabled={p.blocked} onClick={() => p.repeat(true)}>
          <Icon name="refresh" size={17}/>
        </button>}
        {preview && <button onClick={() => p.showText(preview)}>마크다운 보기</button>}
        {!p.readOnly && t.initialDraft && <button type="button" aria-haspopup="dialog" onClick={()=>openDraft(true)}>
          <Icon name="clock" size={16}/>최초 원고 보기
        </button>}
        {p.documentActions}
      </div> : <div className="earlier-actions" aria-hidden="true"/>}
      {p.latest && !p.readOnly && t.status==="completed" && t.answer &&
        <small className="answer-check">AI가 작성한 내용은 보고·결재 전에 원문과 대조해 주세요.</small>}
      {combined && p.combined && <Combined parts={p.combined} open={p.openSource} show={setCombined}/>}
      {draftOpen && !p.readOnly && t.initialDraft && <InitialDraft final={t.status==="completed"?display:undefined} text={t.initialDraft} refs={t.refs}
        source={p.source} save={p.save} blocked={p.blocked} restoreDraft={p.restoreDraft} close={()=>openDraft(false)}/>}
    </article>
  );
}

// Only render the extra Markdown when opened. Keep final-answer actions and
// the editor's approval hash bound to the saved answer, never to this preview.
function InitialDraft({text,final,refs,close,source,save,blocked,restoreDraft}:
  Pick<Props,"source"|"save"|"blocked"|"restoreDraft"> & {text:string;final?:string;refs:Turn["refs"];close:()=>void}) {
  const [status,setStatus]=useState("");
  const [highlight,setHighlight]=useState(false);
  const {body,broken}=useMemo(()=>answerView(text,refs),[text,refs]);
  async function copy() {
    try { await navigator.clipboard.writeText(text); setStatus("복사됨"); }
    catch { setStatus("복사할 수 없습니다. MD 파일을 내려받아 주세요."); }
  }
  return <Modal title="최초 원고" close={close} variant={final?"initial-draft compare-draft":"initial-draft"}>
    <div className="panel-body">
      <section>{final&&<h3>최초 원고</h3>}
        {final&&highlight?<RevisionText before={body} after={final} side="before"/>:
          <Body text={answerNotices(fencedMarkdown(body)??body)} source={source} refs={refs}/>}
      {broken && <small>일부 출처 표시를 연결하지 못했습니다. 해당 내용의 근거를 확인하세요.</small>}
      </section>
      {final&&<section><h3>편집 결과</h3>{highlight?
        <RevisionText before={body} after={final} side="after"/>:<Body text={final} source={source} refs={refs}/>}</section>}
    </div>
    <div className="draft-recovery">
      <small>복구하면 서식 적용 전 원고가 입력창에 들어갑니다. 대화와 문서는 그대로 유지됩니다.</small>
      <div className="data-actions">
        {final&&<button type="button" aria-pressed={highlight} onClick={()=>setHighlight(!highlight)}>변경 문구 강조</button>}
        <button type="button" onClick={copy}>원문 복사</button>
        <button type="button" onClick={()=>save(text,"최초 원고.md")}>MD 다운로드</button>
        <button type="button" disabled={blocked} onClick={()=>{if(restoreDraft(text))close();}}>입력창으로 복구</button>
      </div>
      {status && <small role="status">{status}</small>}
    </div>
  </Modal>;
}

export function Question({text}:{text:string}){
  const [result,setResult]=useState("");
  useEffect(()=>{
    if(!result)return;
    const timer=setTimeout(()=>setResult(""),1800);
    return ()=>clearTimeout(timer);
  },[result]);
  async function copy(){
    try{await navigator.clipboard.writeText(text);setResult("복사됨");}
    catch{setResult("직접 선택해 복사하세요");}
  }
  return <>
    <p className="question" dir="auto">{text}</p>
    <button type="button" className="copy-question icon-btn" aria-label="질문 복사" title="질문 복사" onClick={copy}>
      <Icon name={result==="복사됨"?"check":"copy"} size={16}/>
    </button>
    {result&&<small className="question-status" role="status">{result}</small>}
  </>;
}
