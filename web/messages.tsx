import { attachmentNotice } from "./attachmentNotice";
import { deferredModule } from "./deferred";
import { memo, useEffect, useMemo, useRef, useState } from "react";
import { answerView, citedNumbers, reportCopy } from "./citations";
import { fencedMarkdown, referenceMarkdown, reportParagraphs } from "./referenceMarkdown";
import { Brand, Icon, useAction } from "./ui";
import type { Doc, Turn } from "./chatTypes";
import { DocumentActions, type useDocumentActions } from "./documents";
import { SERVICE_SHORT_NAME } from "./serviceName";
import { policyFormatNotice, responseNotice } from "./turnStream";

import { sourceLocation } from "./citationDisplay";
export { sourceLocation };

function referenceLabel(ref: Turn["refs"][number], doc?:Doc) {
  if (ref.source.startsWith("T")) return ref.location.startsWith("answer") ? "이전 AI 답변" : ref.location.startsWith("question") ? "사용자 발언" : ref.title;
  if (ref.source.startsWith("M")) return ref.title;
  return ref.title + (doc ? " · v"+doc.version+(doc.final||doc.confirmed===doc.id?" · 확정본":"") : "") + (ref.location==="file" || ref.location==="web" ? "" : " · " + sourceLocation(ref.location));
}

const statusText: Record<string, string> = {
  failed: "실행 실패",
  incomplete: "일부만 생성됨",
  cancelled: "작성 중지",
  interrupted: "실행이 끊김",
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
export const Body = memo(function Body({text,source,count}:{text:string;source?:(i:number)=>void;count?:number}) {
  const Formatted = markdown.useModule()?.default ?? PlainBody;
  return text ? <Formatted text={text} source={source} count={count}/> : null;
});

type Props = {
  earlier: boolean;
  documentActions?: React.ReactNode;
  memories?: () => void;
  turn: Turn; index: number; files: ReadonlyMap<string,Doc>; readOnly: boolean; archiveFiles: boolean; author: string;
  copied: boolean; blocked: boolean;
  download: (doc: Pick<Doc, "id" | "name">, archive?: boolean) => void;
  source: (n: number) => void; showText: (value: string) => void;
  save: (answer: string) => void; copy: (answer: string) => void; repeat: (regen: boolean) => void;
};

type TranscriptProps = Pick<Props,"files"|"download"|"save"|"showText"|"blocked"|"readOnly"|"archiveFiles"> & {
  turns: Turn[];
  label: string;
  documents?: ReturnType<typeof useDocumentActions>;
  copied: string | null;
  web: boolean;
  personal: boolean;
  memories: () => void;
  copy: (id: string, answer: string) => void;
  source: (turn: Turn, index: number) => void;
  repeat: (turn: Turn, regenerate: boolean) => void;
};

// Stream chunks and composer keystrokes should update the active message
// without traversing the entire saved thread or losing current callbacks.
export function Transcript(p: TranscriptProps) {
  return <SavedMessages {...p} download={useAction(p.download)} save={useAction(p.save)}
    showText={useAction(p.showText)} memories={useAction(p.memories)} copy={useAction(p.copy)}
    source={useAction(p.source)} repeat={useAction(p.repeat)}/>;
}

const SavedMessages = memo(function SavedMessages(p: TranscriptProps) {
  return p.turns.map((t,index)=><Message key={t.id} turn={t} index={index} files={p.files}
    earlier={!p.readOnly && index < p.turns.length - 12 && typeof IntersectionObserver !== "undefined"}
    author={p.readOnly ? p.label : SERVICE_SHORT_NAME}
    memories={p.personal ? p.memories : undefined} readOnly={p.readOnly} archiveFiles={p.archiveFiles}
    copied={p.copied===t.id} blocked={p.blocked}
    documentActions={p.documents && t.status==="completed" && !!t.answer &&
      <DocumentActions restore={()=>p.repeat(t,false)} latest={index===p.turns.length-1} originals={t.attachments.flatMap(id=>p.files.get(id)??[])} turn={t} docs={p.documents} disabled={p.blocked || p.web}/>}
    download={p.download} source={i=>p.source(t,i)} showText={p.showText}
    save={p.save} copy={answer=>p.copy(t.id,answer)} repeat={regen=>p.repeat(t,regen)}/>);
});

function Message(p: Props) {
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
  const t = p.turn;
  const formatFailure = t.status==="incomplete" && t.receipts?.find(r=>r.operation==="policy_format" && r.result!=="completed");
  const context = new Set(t.receipts?.flatMap(r=>r.contextReferences??[]));
  const gaps = t.receipts?.flatMap(r => r.attachmentGaps ?? []);
  const changes = t.receipts?.flatMap(r => r.memoryActions ?? []);
  const usedSkills = t.status === "completed" ? [...new Set(t.receipts?.flatMap(r =>
    (r.writingSkills ?? (r.writingSkill ? [r.writingSkill] : [])).flatMap(method =>
      method.kind === "draft" || method.delivery === "revision" ? [] :
      method.title ? [method.title] : [])))] : [];
  const {answer, clean, preview, cited, broken} = useMemo(() => {
    const {body:answer,broken} = answerView(referenceMarkdown(t.answer), t.refs.length);
    const clean=reportCopy(answer,t.refs.length);
    const report = t.receipts?.some(r => r.reportMethodSha256 ||
      (r.operation === "policy_format" && r.result === "completed"));
    const fenced = fencedMarkdown(answer);
    const preview = report ? reportParagraphs(fenced ?? answer) : fenced;
    return {answer, clean, preview, broken, cited: citedNumbers(preview ?? answer, t.refs.length)};
  }, [t.answer,t.refs.length,t.receipts]);
  const start=t.receipts?.find(r=>r.documentStart)?.documentStart;
  const calls=t.receipts?.filter(r=>r.seconds!=null && "first_delta_seconds" in r) ?? [];
  const timing=t.receipts?.find(r=>r.generationSeconds!=null);
  const duration=timing?.generationSeconds;
  const firstDelta=calls.find(r=>r.first_delta_seconds!=null)?.first_delta_seconds;
  const congestion=t.receipts?.find(r=>r.operation==="provider_rate_limit");
  const stopped=t.receipts?.find(r=>r.operation==="cancelled" || r.operation==="cancel_reason" || r.operation==="provider_error")?.error;
  const documents=new Set(t.refs.filter((r,i)=>r.source.startsWith("D")&&cited.has(i+1)).map(r=>r.source));
  const references=t.refs.flatMap((r,i)=>((cited.has(i+1) && (!p.readOnly || r.excerpt)) || r.location==="web") ? [
    <button className="ref" key={i} title={r.title + " · " + sourceLocation(r.location)} onClick={()=>p.source(i)}>
      <strong>S{i+1}</strong><span> · {referenceLabel(r,p.files.get(r.source))}</span>
    </button>] : []);
  return (
    <article id={t.id} ref={box} onFocusCapture={full ? undefined : ()=>setReady(true)}>
      <div className="from-user">
        {p.readOnly && <small>{p.index + 1}번째 질문</small>}
        <p className="question" dir="auto">{t.question}</p>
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
        {!p.readOnly && <button className="edit-question icon-btn" title="이 질문을 현재 대화에서 다시 쓰기" aria-label="질문 다시 쓰기"
          disabled={p.blocked} onClick={() => p.repeat(false)}><Icon name="pen" size={16}/></button>}
      </div>
      <div className="author"><Brand size={22}/>{p.author}</div>
      {!p.readOnly && (t.model || start) && <small className="turn-origin">
        {t.model && ({solar:"Solar Mini 4.5",luna:"GPT-6 Luna",inkling:"Inkling 2 Small"}[t.model] ?? t.model)}
        {t.receipts?.some(r=>r.currentOnly) && " · 이번 질문·첨부만"}
      </small>}
      {!p.readOnly && (duration!=null || !!calls.length || !!usedSkills.length || !!context.size || start) && <details className="turn-timing">
        <summary>처리 상세</summary>
        {!!context.size && <div>모델에 전달한 이전 자료 · {context.size}구간</div>}
        {start && <div>작업본 본문 {start.body}번 / 표 {start.cell}번부터 · F는 이번 조회 번호</div>}
        {!!usedSkills.length && <p className="applied-writing">
          <Icon name="file" size={14}/><span>사용한 스킬 · {usedSkills.join(" · ")}</span>
        </p>}
        {duration!=null && <span title="자료 준비부터 생성 종료까지, 저장 및 화면 표시 제외">서버 처리 {duration.toFixed(1)}초</span>}
        {!!calls.length && <span title="도구 조회와 저장 시간은 모델 호출 합계에서 제외됩니다">
          {" · 모델 "+calls.length+"회 "+calls.reduce((sum,r)=>sum+(r.seconds??0),0).toFixed(1)+"초"}
          {firstDelta!=null && " · 모델 첫 출력 "+firstDelta.toFixed(1)+"초"}
        </span>}
        {timing?.contextSeconds!=null && <span> · 자료 준비 {timing.contextSeconds.toFixed(2)}초</span>}
        {timing?.toolSeconds!=null && <span> · 도구 실행 {timing.toolSeconds.toFixed(2)}초</span>}
        {timing?.postSeconds!=null && <span> · 응답 정리 {timing.postSeconds.toFixed(2)}초</span>}
      </details>}
      {full ? <Body text={preview ?? answer} source={p.readOnly?undefined:p.source} count={t.refs.length}/> : <PlainBody text={preview ?? answer}/>}
      {congestion && <small role="status">모델 요청 한도로 중단됐습니다. {congestion.retryAfter ? "당시 권장 대기 시간 "+Math.ceil(congestion.retryAfter)+"초. " : ""}다시 요청할 수 있습니다.</small>}
      {!congestion && t.status !== "completed" && <span className="notice" role={t.status==="running" ? "status" : undefined}>{formatFailure ? policyFormatNotice(formatFailure.error) : stopped && stopped!=="stopped" ? responseNotice(stopped) : statusText[t.status] ?? t.status}</span>}
      <div className="references">
        {p.memories && t.status === "completed" && !!changes?.length &&
          <button className="ref" type="button" onClick={p.memories}>
            {changes.length === 1 && t.receipts?.some(r=>r.memoryReason==="repeated_preference")
              ? "반복한 작성 방식 기억됨"
              : changes.length === 1 ? {save:"기억 저장됨",update:"기억 정정됨",forget:"기억 삭제됨"}[changes[0]]
              : "기억 " + changes.length + "건 변경됨"} · 관리
          </button>}
        {!p.readOnly && !!gaps?.length && <details className="context-sources">
          <summary>첨부 {gaps.length}개에 전달되지 않은 원문 또는 추출 제한이 있습니다</summary>
          {gaps.map(g => <div key={g.source}>
            <strong>{p.files.get(g.source)?.name ?? "첨부파일"} · {g.version}판</strong>
            {g.total ? " · 본문 "+g.provided+"/"+g.total+"개 구간 전달" : " · 추출된 본문 없음"}
            {g.status!=="extracted" && <div>{attachmentNotice(p.files.get(g.source)) || "일부 내용은 원본에서 확인하세요."}</div>}
            {!!g.missing.length && <div>미전달 구간 예시 {g.missing.map(([a,b])=>a===b?a:a+"–"+b).join(", ")}</div>}
          </div>)}
        </details>}
        {!p.readOnly && !!context.size && <details className="context-sources">
          <summary>이전 자료 {new Set(t.refs.filter((_,i)=>context.has(i+1)).map(r=>r.source)).size}개 전달됨</summary>
          <small>자동으로 찾은 참고 자료입니다. 답변에서 인용한 내용은 근거 출처에 따로 표시합니다.</small>
          {t.refs.map((r,i)=>context.has(i+1) && <button className="ref" key={i} onClick={()=>p.source(i)}>
            <strong>S{i+1}</strong> · {referenceLabel(r,p.files.get(r.source))}
          </button>)}
        </details>}
        {broken && <small>일부 출처 표시를 연결하지 못했습니다. 해당 내용의 근거를 확인하세요.</small>}
        {references.length>0 && (p.readOnly ? references : <details className="context-sources">
          <summary>근거 출처 · {documents.size>0 && <>파일 {documents.size}개 · </>}근거 {references.length}곳</summary>
          {references}
        </details>)}
      </div>
      {full ? <div className="actions">
        {answer && <>
          <button title="원문 복사" aria-label={p.copied ? "복사됨" : "원문 복사"}
            onClick={() => p.copy(answer)}><Icon name={p.copied ? "check" : "copy"} size={17}/></button><span className="copy-notice" role="status">{p.copied?"복사됨":""}</span>
          {clean!==answer && <button onClick={()=>p.copy(clean)} title="줄 끝의 출처 번호와 공백 제외">보고용 복사</button>}
          <button title="MD 다운로드" aria-label="MD 다운로드" onClick={() => p.save(answer)}>
            <Icon name="download" size={18}/>
          </button>
        </>}
        {!p.readOnly && <button title="이 대화에서 다시 답변 받기" aria-label="재생성" disabled={p.blocked} onClick={() => p.repeat(true)}>
          <Icon name="refresh" size={17}/>
        </button>}
        {preview && <button onClick={() => p.showText(preview)}>마크다운 보기</button>}
        {p.documentActions}
      </div> : <div className="earlier-actions" aria-hidden="true"/>}
    </article>
  );
}
