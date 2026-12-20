import { memo, useEffect, useRef, useState, type DragEvent, type ReactNode } from "react";
import type { Doc, FileIndex } from "./chatTypes";
import { Icon } from "./ui";
import { WorkspaceOptions, workspaceTitle, type Space } from "./workspace";
import type { UploadItem } from "./uploadQueue";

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

export type LibraryFilters={query:string;latest:boolean;space?:WorkspaceSelection};
type Props = {
  filters: {current:LibraryFilters};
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
  upload: (files:File[],workspace:string,progress:(items:UploadItem[])=>void) => Promise<UploadItem[]>;
  attach: (id: string) => void;
  open?: (doc: Doc) => void;
  download: (doc: Doc) => void;
  permit: (id: string, enabled: boolean) => void;
  remove: (id: string) => void;
  manage: (path: string, method: string, body?: unknown) => Promise<unknown>;
  children: ReactNode;
};

type Result = { docs: Doc[]; query: string; rows: Map<string, FileIndex> | null };

const FILE_DRAG = "application/x-galpi-workspace-file";
const fileWorkspace = (doc:Doc) => doc.workspace===undefined ? "" : doc.workspace;
type WorkspaceSelection = string | null | undefined;

export function FileLibrary(p: Props) {
  const { docs, search, spaces } = p;
  const [query, setQuery] = useState(p.filters.current.query);
  const [latest, setLatest] = useState(p.filters.current.latest);
  const [inspected, setInspected] = useState(false);
  const [result, setResult] = useState<Result>();
  const [selectedSpace, setSelectedSpace] = useState<WorkspaceSelection>(p.filters.current.space);
  useEffect(()=>{p.filters.current={query,latest,space:selectedSpace};},[query,latest,selectedSpace,p.filters]);
  const [editing,setEditing] = useState<"create"|"rename">();
  const [title,setTitle] = useState("");
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const [notice,setNotice] = useState("");
  const [progress,setProgress] = useState<UploadItem[]>([]);
  const [failures,setFailures] = useState<{items:UploadItem[];workspace:string}>();
  const filePicker=useRef<HTMLInputElement>(null);
  const operation=useRef(false);
  const drag=useRef<string|null>(null);
  const [dropTarget,setDropTarget]=useState<string>();
  const active = spaces?.find(s=>s.name===selectedSpace);
  const scope = typeof selectedSpace==="string" && selectedSpace!=="" && !active ? undefined : selectedSpace;
  const scoped = scope===undefined ? docs : docs.filter(doc=>fileWorkspace(doc)===scope);
  const uploadScope=scope ?? "";
  const blocked=p.blocked || busy;
  const canMove=!!spaces && !blocked && !p.editorOpen;
  const canUpload=!blocked && !p.web;

  const term = query.trim();
  const [attempt,retry]=useState(0);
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
  }, [docs, term, search, needsIndex, attempt]);

  async function perform(action:()=>Promise<void>) {
    if (operation.current || p.blocked) return;
    operation.current=true;
    setBusy(true);
    setError("");
    setNotice("");
    try { await action(); }
    catch(err) { setError(err instanceof Error ? err.message : String(err)); }
    finally {operation.current=false;setBusy(false);}
  }
  function editWorkspace(kind:"create"|"rename") {
    setTitle(kind==="rename" && active ? active.title||active.name : "");
    setEditing(kind);
    setError("");
  }
  function persistWorkspace() {
    if(!title.trim() || !editing) return;
    void perform(async()=>{
      const value = await p.manage("/workspaces",editing==="create"?"POST":"PUT",
        editing==="create"?{title}:{workspace:active?.name,title}) as Space;
      setSelectedSpace(value.name);
      setEditing(undefined);
    });
  }
  function deleteWorkspace() {
    if(!active || !confirm(`‘${active.title||active.name}’ 업무공간을 삭제할까요?`)) return;
    void perform(async()=>{
      await p.manage("/workspaces","DELETE",{workspace:active.name});
      setSelectedSpace(undefined);
    });
  }
  function moveFile(doc:Doc,to:string) {
    if(!canMove || fileWorkspace(doc)===to) return;
    void perform(async()=>{
      await p.manage("/files/"+doc.id+"/workspace","PUT",{workspace:to,previous:fileWorkspace(doc)});
      setNotice(doc.name+" · "+workspaceTitle(spaces,to)+" 이동 완료");
    });
  }
  function uploadFiles(files:File[],workspace:string) {
    if(!files.length || !canUpload) return;
    void perform(async()=>{
      setFailures(undefined);
      try {
        const results=await p.upload(files,workspace,setProgress);
        const failed=results.filter(x=>x.error);
        if(failed.length) setFailures({items:failed,workspace});
        const added=results.filter(x=>x.id).length;
        if(added) setNotice(workspaceTitle(spaces,workspace)+"에 파일 "+added+"개 등록");
      } finally { setProgress([]); }
    });
  }
  function dragStart(event:DragEvent,doc:Doc) {
    if(!canMove){event.preventDefault();return;}
    drag.current=doc.id;
    event.dataTransfer.setData(FILE_DRAG,doc.id);
    event.dataTransfer.effectAllowed="move";
  }
  function clearDrag() {drag.current=null;setDropTarget(undefined);}
  function dragOver(event:DragEvent,workspace:WorkspaceSelection,key:string) {
    const external=event.dataTransfer.types.includes("Files");
    const internal=!!drag.current && event.dataTransfer.types.includes(FILE_DRAG) && typeof workspace==="string";
    if(!external&&!internal)return;
    event.preventDefault();event.stopPropagation();
    const allow=external ? canUpload && workspace!==null : canMove && docs.some(d=>d.id===drag.current && fileWorkspace(d)!==workspace);
    event.dataTransfer.dropEffect=allow ? external?"copy":"move" : "none";
    setDropTarget(allow?key:undefined);
  }
  function drop(event:DragEvent,workspace:WorkspaceSelection) {
    const files=Array.from(event.dataTransfer.files);
    const origin=drag.current;
    event.preventDefault();event.stopPropagation();clearDrag();
    if(files.length && workspace!==null) uploadFiles(files,workspace??"");
    else if(origin && typeof workspace==="string" && event.dataTransfer.getData(FILE_DRAG)===origin) {
      const doc=docs.find(d=>d.id===origin);
      if(doc) moveFile(doc,workspace);
    }
  }
  const rows = result?.docs === docs && result.query === term ? result.rows : undefined;
  const failed = needsIndex && rows === null;
  const loading = needsIndex && rows === undefined && (!!term || latest);
  const filtered = failed ? [] : !search || (!term && !latest) ? scoped :
    !rows ? [] : scoped.filter(d => latest ? rows.get(d.id)?.newest === d.id : rows.has(d.id));
  const caption = failed ? "검색 실패" : term ? "검색 결과" : latest ? "최신 파일" : "파일";

  function folder(name:WorkspaceSelection,label:string,count:number) {
    const key=name===undefined?"all":name===null?"original":"space:"+name;
    return <button key={key} type="button" className={"workspace-folder"+(scope===name?" selected":"")}
      aria-pressed={scope===name} data-workspace={typeof name==="string"?name:undefined}
      data-drag-over={dropTarget===key?"true":undefined} onClick={()=>{setSelectedSpace(name);setEditing(undefined);}}
      onDragOver={e=>dragOver(e,name,key)} onDragLeave={()=>setDropTarget(undefined)} onDrop={e=>drop(e,name)}>
      <Icon name={name===undefined?"file":"folder"} size={17}/><span>{label}</span><small>{count}</small>
    </button>;
  }
  return <section id="library" className={spaces?"workspace-library":undefined}>
    {spaces && <nav className="workspace-rail" aria-label="업무공간 관리">
      <div className="workspace-rail-head"><b>업무공간 관리</b>
        <button className="icon-btn" aria-label="새 업무공간" title="새 업무공간" disabled={blocked} onClick={()=>editWorkspace("create")}><Icon name="plus"/></button></div>
      {editing && <form className="workspace-name-form" onSubmit={e=>{e.preventDefault();persistWorkspace();}}>
        <label>업무공간 이름<input aria-label="업무공간 이름" autoFocus required maxLength={200} value={title} onChange={e=>setTitle(e.target.value)} disabled={blocked}/></label>
        <div><button className="secondary" type="button" disabled={blocked} onClick={()=>setEditing(undefined)}>취소</button>
          <button className="primary" type="submit" disabled={blocked||!title.trim()}> {editing==="create"?"만들기":"저장"}</button></div>
      </form>}
      <div className="workspace-folders">
        {folder(undefined,"전체 파일",docs.length)}
        {folder("","기본 업무공간",docs.filter(d=>fileWorkspace(d)==="").length)}
        {spaces.map(s=>folder(s.name,s.title||s.name,docs.filter(d=>fileWorkspace(d)===s.name).length))}
        {docs.some(d=>fileWorkspace(d)===null) && folder(null,"원래 대화만",docs.filter(d=>fileWorkspace(d)===null).length)}
      </div>
      <p className="workspace-rail-tip">파일을 다른 업무공간으로 끌어 이동할 수 있습니다.</p>
    </nav>}
    <div className="workspace-files" onDragOver={e=>{if(e.dataTransfer.types.includes("Files"))dragOver(e,scope===null?null:uploadScope,"files");}}
      onDragLeave={e=>{if(!(e.relatedTarget instanceof Node)||!e.currentTarget.contains(e.relatedTarget))setDropTarget(undefined);}}
      onDrop={e=>{if(e.dataTransfer.types.includes("Files"))drop(e,scope===null?null:uploadScope);}} data-drag-over={dropTarget==="files"?"true":undefined}>
      {spaces && <div className="workspace-heading">
        <h3>{scope===undefined?"전체 파일":workspaceTitle(spaces,scope)}</h3>
        {active && <div className="workspace-heading-actions">
          <button className="icon-btn" aria-label="업무공간 이름 변경" title="업무공간 이름 변경" disabled={blocked} onClick={()=>editWorkspace("rename")}><Icon name="pen" size={17}/></button>
          <button className="icon-btn" aria-label="업무공간 삭제" title="업무공간 삭제" disabled={blocked} onClick={deleteWorkspace}><Icon name="trash" size={17}/></button>
        </div>}
      </div>}
      {active && <label className="workspace-discovery"><input type="checkbox" checked={active.discoverable} disabled={blocked}
        onChange={e=>{const enabled=e.target.checked;void perform(async()=>{await p.manage("/workspaces/discovery","PUT",{workspace:active.name,enabled});});}}/>기본 대화에서도 참조</label>}
      {!!error && <p className="workspace-feedback" role="alert">{error}</p>}
      {!!notice && <p className="workspace-feedback" role="status">{notice}</p>}
      <div className="file-toolbar">
        <div className="file-tools">
          {!!docs.length && search && <div className="file-finder"><Icon name="search" size={18}/>
            <input type="search" aria-label="파일명 또는 본문 검색" placeholder="파일명 또는 본문 검색"
              maxLength={256} value={query} onChange={e=>setQuery(e.currentTarget.value)}/>
          </div>}
          <input type="file" aria-label="업무공간 파일 첨부" ref={filePicker} hidden multiple disabled={!canUpload||scope===null} onChange={e=>{
            const files=Array.from(e.currentTarget.files??[]);e.currentTarget.value="";uploadFiles(files,uploadScope);
          }}/>
          <button className="primary" disabled={!canUpload||scope===null} onClick={()=>filePicker.current?.click()}><Icon name="plus" size={17}/>파일 첨부</button>
        </div>
        {!!docs.length && <div className="file-filters">
          <span role="status">{loading ? "검색 중…" : caption+" "+filtered.length+"개"}</span>
          {search && <label><input type="checkbox" checked={latest} disabled={failed} onChange={e=>setLatest(e.target.checked)}/> 최신 판본만</label>}
        </div>}
      </div>
      {!!progress.length && <p role="status">파일 등록 중 · {progress.filter(i=>i.id||i.error).length}/{progress.length}</p>}
      {failures && <div role="alert" className="workspace-feedback">
        {failures.items.map((item,i)=><p key={i}>{item.file.name} · {item.error}</p>)}
        <button className="secondary" disabled={!canUpload} onClick={()=>uploadFiles(failures.items.map(i=>i.file),failures.workspace)}>실패한 파일 다시 시도</button>
      </div>}
      {!scoped.length && <div className="files-empty"><Icon name="folder" size={36}/>
        <strong>저장된 파일이 없습니다</strong><span>파일을 끌어 놓거나 첨부하세요.</span></div>}
      {failed && <p role="alert">검색에 실패했습니다. 검색어와 최신 판본 필터는 유지합니다. <button onClick={()=>retry(n=>n+1)}>다시 검색</button></p>}
      {!!scoped.length && !failed && !loading && !filtered.length && <div className="files-empty"><Icon name="search" size={32}/>
        <strong>일치하는 파일이 없습니다</strong><button className="secondary" onClick={()=>{setQuery("");}}>현재 공간에서 검색어 지우기</button></div>}
      {filtered.map(doc => <FileRow key={doc.id} doc={doc} library={{...p,blocked}}
        index={rows?.get(doc.id)} inspect={setInspected} canMove={canMove} move={moveFile} dragStart={dragStart} dragEnd={clearDrag}/>)}
      {p.children}
    </div>
  </section>;
}

function quickActions(p: Props, d: Doc) {
  return <>
    {p.open && /\.hwpx?$/i.test(d.name) &&
      <button className="icon-btn" title="온편집에서 열기" aria-label={"온편집에서 열기"+" · "+d.name+" v"+d.version} disabled={p.blocked || p.web}
        onClick={()=>p.open?.(d)}><Icon name="editor"/><span>온편집에서 열기</span></button>}
    <button className="icon-btn" title="원본 다운로드" aria-label={"원본 다운로드"+" · "+d.name+" v"+d.version}
      onClick={()=>p.download(d)}><Icon name="download"/><span>원본 다운로드</span></button>
  </>;
}

type Row = {doc: Doc; library: Props; index?: FileIndex; inspect: (value: boolean) => void; canMove:boolean;
  move:(doc:Doc,space:string)=>void; dragStart:(event:DragEvent,doc:Doc)=>void; dragEnd:()=>void};

const FileRow = memo(function FileRow({doc:d, library:p, index, inspect, canMove, move, dragStart, dragEnd}: Row) {
  // Load index details only when opened.
  const [visited, setVisited] = useState(false);
  const attached = p.selected.includes(d.id);
  const label = attached ? "첨부됨" : "대화에 첨부";
  const {label:status, detail} = fileStatus(d);
  const subtitle = p.search && !d.approved && !d.pending ? "모델 사용 차단됨" :
    d.status !== "extracted" ? status : d.pending ? "첨부 시 사용" : d.approved ? "자동 참조" : status;
  return <div className="data-row file-entry">
    <div className="file-line" draggable={canMove} onDragStart={e=>dragStart(e,d)} onDragEnd={dragEnd}>
      <span className="file-kind" aria-hidden="true">
        {d.name.match(/\.([a-z0-9]{1,5})$/i)?.[1].toUpperCase() ?? <Icon name="file"/>}</span>
      <div className="file-caption">
        <b title={d.name}>{d.name}</b>
        <small>{d.version>1 && "v"+d.version+" · "}{subtitle}{p.spaces && " · "+workspaceTitle(p.spaces,fileWorkspace(d))}</small>
      </div>
      <div className="file-quick">
        {quickActions(p,d)}
        <button className="file-attach" aria-label={label+" · "+d.name+" v"+d.version} title={d.name+" · "+label}
          disabled={p.blocked || p.web || attached || p.unavailable(d.id)}
          onClick={()=>p.attach(d.id)}><Icon name={attached ? "check" : "clip"} size={17}/>
          <span>{label}</span></button>
      </div>
    </div>
    <details className="file-options" onKeyDown={event=>{
      if(event.key==="Escape" && event.currentTarget.open) {
        event.preventDefault();
        event.stopPropagation();
        event.currentTarget.open=false;
        event.currentTarget.querySelector("summary")?.focus();
      }
    }} onToggle={e=>{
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
          {d.pending ? "첨부 시 사용" : d.approved ? "자동 참조" : "모델 사용 차단"}
        </small>}
        <small className="warnings">{detail}</small>
        {p.spaces && <label className="file-workspace-move">업무공간 이동
          <select aria-label={d.name+" 업무공간 이동"} disabled={!canMove} value={fileWorkspace(d)??"__original_only__"}
            onChange={e=>move(d,e.target.value)}>
            {fileWorkspace(d)===null && <option value="__original_only__" disabled>원래 대화만</option>}
            <WorkspaceOptions spaces={p.spaces}/>
          </select></label>}
        <div className="data-actions">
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
