import { memo, useEffect, useState, type ReactNode } from "react";
import type { Doc, FileIndex } from "./chatTypes";
import { Icon } from "./ui";
import { FileScope, type Space } from "./workspace";

const statusLabels: Record<string, string> = {
  extracted: "본문 추출 완료",
  empty: "빈 문서",
  visual: "이미지",
  partial: "일부만 추출됨",
  failed: "본문 추출 실패",
};

export function fileStatus(doc: Doc) {
  const warnings: string[] = JSON.parse(doc.warnings);
  const visualOnly = doc.status === "partial" && /\.hwpx$/i.test(doc.name)
    && warnings.includes("visual_content_not_extracted")
    && warnings.every(w => ["visual_content_not_extracted", "preview_incomplete_body_used", "hwpx_detected_by_content"].includes(w));
  if (visualOnly) return {
    label: "본문 완료 · 그림 포함", state: "visual",
    detail: "본문과 표는 추출되었습니다. 그림·도형 등은 별도 시각자료이며, 지원되는 그림은 이미지 인식 모델에서 참고합니다.",
  };
  return {label: statusLabels[doc.status] ?? doc.status, state: doc.status, detail: warnings.join(", ")};
}

type Props = {
  docs: Doc[];
  selected: string[];
  blocked: boolean;
  web: boolean;
  directChat: boolean;
  editorOpen: boolean;
  spaces?: Space[];
  search?: (query: string) => Promise<FileIndex[]>;
  modelName: (id: string) => string | undefined;
  unavailable: (id: string) => boolean;
  upload: () => void;
  attach: (id: string) => void;
  open?: (doc: Doc) => void;
  download: (doc: Doc) => void;
  permit: (id: string, enabled: boolean) => void;
  remove: (id: string) => void;
  saveLink: (path: string, method: string, body?: unknown) => void;
  children: ReactNode;
};

type Result = { docs: Doc[]; query: string; rows: Map<string, FileIndex> | null };

export function FileLibrary(p: Props) {
  const { docs, search } = p;
  const [query, setQuery] = useState("");
  const [latest, setLatest] = useState(false);
  const [inspected, setInspected] = useState(false);
  const [result, setResult] = useState<Result>();
  // The ordinary list already has names and permissions. Only load index and
  // edition metadata for a filter or an opened details panel.
  const term = query.trim();
  const needsIndex = !!search && docs.length > 0 && (!!term || latest || inspected);
  useEffect(() => {
    if (!needsIndex || !search) return;
    let current = true;
    const timer = window.setTimeout(async () => {
      try {
        const rows = await search(term);
        if (current) setResult({docs, query:term, rows:new Map(rows.map(row => [row.id, row]))});
      } catch {
        if (current) setResult({docs, query:term, rows:null});
      }
    }, term ? 160 : 0);
    return () => {current = false; window.clearTimeout(timer);};
  }, [docs, term, search, needsIndex]);

  const rows = result?.docs === docs && result.query === term ? result.rows : undefined;
  const failed = needsIndex && rows === null;
  const loading = needsIndex && rows === undefined && (!!term || latest);
  const filtered = !search || failed || (!term && !latest) ? docs :
    !rows ? [] : docs.filter(d => latest ? rows.get(d.id)?.newest === d.id : rows.has(d.id));
  const caption = failed ? "전체 파일" : term ? "검색 결과" : latest ? "최신 파일" : "전체 파일";

  return <section id="library">
    <div className="file-toolbar">
      <div className="file-tools">
        {!!docs.length && search && <div className="file-finder">
          <Icon name="search" size={18}/>
          <input type="search" aria-label="파일명 또는 본문 검색" placeholder="파일명 또는 본문 검색"
            maxLength={256} value={query} onChange={e=>setQuery(e.currentTarget.value)}/>
        </div>}
        <button className="primary" disabled={p.blocked || p.web} onClick={p.upload}>
          <Icon name="plus" size={17}/>파일 첨부</button>
      </div>
      {!!docs.length && <div className="file-filters">
        <span role="status">{loading ? "검색 중…" : caption+" "+filtered.length+"개"}</span>
        {search && <label><input type="checkbox" checked={latest} disabled={failed}
          onChange={e=>setLatest(e.target.checked)}/> 최신 판본만</label>}
      </div>}
    </div>
    {!docs.length && <div className="files-empty"><Icon name="folder" size={36}/>
      <strong>아직 저장된 파일이 없습니다</strong>
      <span>대화에 첨부하거나 온편집에서 저장한 파일이 여기에 모입니다.</span></div>}
    {failed && <p role="alert">본문 검색과 색인 상태를 확인할 수 없어 전체 목록을 표시합니다.</p>}
    {!!docs.length && !loading && !filtered.length && <div className="files-empty">
      <Icon name="search" size={32}/><strong>일치하는 파일이 없습니다</strong>
      <button className="secondary" onClick={()=>{setQuery("");setLatest(false);}}>전체 파일 보기</button>
    </div>}
    {filtered.map(doc => <FileRow key={doc.id} doc={doc} library={p}
      index={rows?.get(doc.id)} inspect={setInspected}/>)}
    {p.children}
  </section>;
}

function quickActions(p: Props, d: Doc) {
  return <>
    {p.open && /\.hwpx?$/i.test(d.name) &&
      <button className="icon-btn" title="온편집에서 열기" aria-label="온편집에서 열기" disabled={p.blocked || p.web}
        onClick={()=>p.open?.(d)}><Icon name="editor"/><span>온편집에서 열기</span></button>}
    <button className="icon-btn" title="원본 다운로드" aria-label="원본 다운로드"
      onClick={()=>p.download(d)}><Icon name="download"/><span>원본 다운로드</span></button>
  </>;
}

type Row = {doc: Doc; library: Props; index?: FileIndex; inspect: (value: boolean) => void};

const FileRow = memo(function FileRow({doc:d, library:p, index, inspect}: Row) {
  // Keep any unfinished workspace edit when the user collapses the details.
  const [visited, setVisited] = useState(false);
  const attached = p.selected.includes(d.id);
  const label = attached ? "첨부됨" : "대화에 첨부";
  const {label:status, detail} = fileStatus(d);
  const subtitle = p.search && !d.approved && !d.pending ? "모델 사용 차단됨" :
    d.status !== "extracted" ? status : d.pending ? "첨부 시 사용" : d.approved ? "자동 참조 허용" : status;
  return <div className="data-row file-entry">
    <div className="file-line">
      <span className="file-kind" aria-hidden="true">
        {d.name.match(/\.([a-z0-9]{1,5})$/i)?.[1].toUpperCase() ?? <Icon name="file"/>}</span>
      <div className="file-caption">
        <b title={d.name}>{d.name}</b>
        <small>{d.version>1 && "v"+d.version+" · "}{subtitle}</small>
      </div>
      <div className="file-quick">
        {quickActions(p,d)}
        <button className="file-attach" aria-label={label} title={label}
          disabled={p.blocked || p.web || attached || p.unavailable(d.id)}
          onClick={()=>p.attach(d.id)}><Icon name={attached ? "check" : "clip"} size={17}/>
          <span>{label}</span></button>
      </div>
    </div>
    <details className="file-options" onToggle={e=>{
      if (e.currentTarget.open) {
        setVisited(true);
        inspect(true);
      }
    }}>
      <summary className="icon-btn" title="상세 정보 및 관리" aria-label={d.name+" 상세 정보 및 관리"}>
        <Icon name="dots"/></summary>
      {visited && <div className="file-inspector">
        <div className="mobile-file-tools">{quickActions(p,d)}</div>
        <b>{d.name}</b> <small>v{d.version} · {status}</small>
        {p.search && <small className="account-index">
          {index && <>
            {index.origin && p.modelName(index.origin)+" 원본 · "}
            {index.editions>1 && (index.newest===d.id ? "최신 판본 · " : "이전 판본 · ")}
            {!index.total ? "본문 색인 없음" : index.ready===index.total ? "키워드·의미 검색" :
              index.ready ? "의미 색인 "+index.ready+"/"+index.total : "키워드 검색"} · {index.total}개 구간
            {index.model && " · "+p.modelName(index.model)+"만 허용"}{" · "}
          </>}
          {d.pending ? "첨부 시 사용" : d.approved ? "자동 참조 허용" : "모델 사용 차단"}
        </small>}
        <small className="warnings">{detail}</small>
        {p.spaces && <FileScope key={d.workspace} doc={d} save={p.saveLink} disabled={p.blocked || p.editorOpen}/>}
        <div className="data-actions">
          {p.search && d.pending && <button disabled={p.blocked} onClick={()=>p.permit(d.id,true)}>자동 참조 허용</button>}
          {p.directChat ? <button disabled={p.blocked} onClick={()=>p.permit(d.id,p.unavailable(d.id))}>
            {p.unavailable(d.id) ? "사용 차단 해제" : "대화에서 사용 차단"}
          </button> : <label><input type="checkbox" checked={!!d.approved} disabled={p.blocked}
            onChange={e=>p.permit(d.id,e.target.checked)}/>전송 허용</label>}
          <button className="danger" disabled={p.blocked} onClick={()=>{
            if (window.confirm("이 자료를 삭제할까요? 이전 대화에서도 원본을 열 수 없게 됩니다.")) p.remove(d.id);
          }}>자료 삭제</button>
        </div>
      </div>}
    </details>
  </div>;
});

// Compare every field (including upload grants and workspace) before reusing
// the previous snapshot. Equal ids alone do not imply equal permissions.
export function sameFiles(previous: Doc[], files: Doc[]) {
  return previous.length === files.length && previous.every((doc, i) => {
    const next = files[i];
    const keys = Object.keys(doc) as (keyof Doc)[];
    return keys.length === Object.keys(next).length && keys.every(k=>doc[k] === next[k]);
  });
}
