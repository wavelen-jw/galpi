import { memo, useMemo } from "react";
import Markdown from "react-markdown";
import gfm from "remark-gfm";
import { citedNumbers } from "./citations";
import { fencedMarkdown, referenceMarkdown } from "./referenceMarkdown";
import { Brand, Icon } from "./ui";
import type { Doc, Turn } from "./chatTypes";

const statusText: Record<string, string> = {
  failed: "실행 실패",
  incomplete: "일부만 생성됨",
  cancelled: "중지됨",
  interrupted: "실행이 끊김",
  running: "응답 중",
  reference_missing: "제공된 기록에 답변 없음",
};

// Don't reparse an entire transcript on every keystroke or streaming delta.
export const Body = memo(function Body({ text }: {text: string}) {
  return <div className="markdown" dir="auto">
    <Markdown remarkPlugins={[gfm]} components={{
      img: ({ alt }) => <span>{alt}</span>,
      a: ({href,children}) => <a href={href} target="_blank" rel="noreferrer">{children}</a>,
      table: ({node: _node, ...props}) => <div className="table-view" tabIndex={0} role="region" aria-label="표"><table {...props}/></div>,
    }}>{text}</Markdown>
  </div>;
});
type Props = {
  documentActions?: React.ReactNode;
  memories?: () => void;
  turn: Turn; index: number; docs: Doc[]; readOnly: boolean; archiveFiles: boolean; author: string;
  copied: boolean; blocked: boolean; canRefer: boolean;
  download: (doc: Pick<Doc, "id" | "name">, archive?: boolean) => void;
  source: (n: number) => void; showText: (value: string) => void;
  save: (answer: string) => void; copy: (answer: string) => void; fork: (regen: boolean) => void;
  target: () => void;
};
export function Message(p: Props) {
  const t = p.turn;
  const context = new Set(t.receipts?.flatMap(r=>r.contextReferences??[]));
  const changes = t.receipts?.flatMap(r => r.memoryActions ?? []);
  const {answer, preview, cited} = useMemo(() => {
    const answer = referenceMarkdown(t.answer);
    const preview = fencedMarkdown(answer);
    return {answer, preview, cited: citedNumbers(preview ?? answer, t.refs.length)};
  }, [t.answer,t.refs.length]);
  return (
    <article id={t.id}>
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
          const doc = p.docs.find(item => item.id === id);
          return doc && <button key={id} className="document" aria-label={doc.name + " · 원본 다운로드"}
              title="원본 다운로드" onClick={() => p.download(doc)}>
            <Icon name="file" size={17}/>{doc.name}<Icon name="download" size={16}/>
          </button>;
        })}
        {!p.readOnly && <button className="edit-question icon-btn" title="수정·분기" aria-label="수정·분기"
          disabled={p.blocked} onClick={() => p.fork(false)}><Icon name="pen" size={16}/></button>}
      </div>
      <div className="author"><Brand size={22}/>{p.author}</div>
      <Body text={preview ?? answer}/>
      {t.status !== "completed" && <span className="notice">{statusText[t.status] ?? t.status}</span>}
      <div className="references">
        {p.memories && t.status === "completed" && !!changes?.length &&
          <button className="ref" type="button" onClick={p.memories}>
            {changes.length === 1 && t.receipts?.some(r=>r.memoryReason==="repeated_preference")
              ? "반복한 작성 방식 기억됨"
              : changes.length === 1 ? {save:"기억 저장됨",update:"기억 정정됨",forget:"기억 삭제됨"}[changes[0]]
              : "기억 " + changes.length + "건 변경됨"} · 관리
          </button>}
        {!p.readOnly && !!context.size && <details className="context-sources">
          <summary>답변에 제공한 이전 자료 {context.size}건</summary>
          {t.refs.map((r,i)=>context.has(i+1) && <button className="ref" key={i} onClick={()=>p.source(i)}>
            <strong>S{i+1}</strong> · {r.title}
          </button>)}
        </details>}
        {t.refs.map((r,i) => ((cited.has(i+1) && (!p.readOnly || r.excerpt)) || r.location === "web") &&
          <button className="ref" key={i} title={r.title + " · " + r.location} onClick={() => p.source(i)}>
            <strong>S{i+1}</strong><span> · {r.title} · {r.location}</span>
          </button>)}
      </div>
      <div className="actions">
        {answer && <>
          <button title="원문 복사" aria-label={p.copied ? "복사됨" : "원문 복사"}
            onClick={() => p.copy(answer)}><Icon name={p.copied ? "check" : "copy"} size={17}/>{p.copied && "복사됨"}</button>
          <button title="MD 다운로드" aria-label="MD 다운로드" onClick={() => p.save(answer)}>
            <Icon name="download" size={18}/>
          </button>
        </>}
        {!p.readOnly && <button title="재생성" aria-label="재생성" disabled={p.blocked} onClick={() => p.fork(true)}>
          <Icon name="refresh" size={17}/>
        </button>}
        {answer && t.status === "completed" && !p.readOnly && <button disabled={p.blocked || !p.canRefer} title="이 답변을 다음 질문에서 참조"
          onClick={p.target}><Icon name="quote" size={15}/>답변 참조</button>}
        {preview && <button onClick={() => p.showText(preview)}>GFM 원문 보기</button>}
        {p.documentActions}
      </div>
    </article>
  );
}
