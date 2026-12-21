import { memo, useEffect, useRef, useState, type DragEvent, type ReactNode } from "react";
import type { Doc, FileIndex } from "./chatTypes";
import {Teams,SharedHits,type TeamClient,type TeamLink,type useInvitationCount} from "./Teams";
import { Icon } from "./ui";
import { WorkspaceOptions, workspaceTitle, type Space } from "./workspace";
import { VersionTools, VersionHints, Comparison, type Hint, type VersionActions } from "./Versions";
import {useLibraryPages} from "./libraryPages";
import type { UploadItem } from "./uploadQueue";

const statusLabels: Record<string, string> = {
  extracted: "본문 추출 완료",
  empty: "빈 문서",
  visual: "이미지",
  partial: "일부만 추출됨",
  failed: "본문 추출 실패",
};

export function AttachmentFormats() {
  return <details className="attachment-formats">
    <summary>지원 파일 형식</summary>
    <div>
      <p><strong>문서</strong> HWP · HWPX · DOCX · PPTX · PDF</p>
      <p><strong>표와 데이터</strong> XLSX · CSV · TSV · JSON</p>
      <p><strong>텍스트</strong> TXT · MD · MARKDOWN</p>
      <p><strong>이미지</strong> PNG · JPG · JPEG · WEBP</p>
      <p><strong>ZIP</strong> 위 파일을 폴더째 묶어 첨부할 수 있습니다. 암호 파일과 ZIP 안의 ZIP은 제외됩니다.</p>
      <p>파일당 64 MiB까지, ZIP은 압축 해제 후 24 MiB와 폴더 포함 120개까지 지원합니다.</p>
      <p>이미지와 글자가 추출되지 않는 PDF 쪽은 한글·영어 문자 인식(OCR)을 사용합니다. 첨부 한 개당 최대 20쪽 또는 이미지 20장이며 ZIP 안에서도 합산합니다. 숫자와 표는 원본을 확인하세요.</p>
    </div>
  </details>;
}

const scanMessages: Record<string,string> = {
  ocr_grid_fallback: "표 검출기를 사용할 수 없어 선을 기준으로 셀을 추정했습니다.",
  ocr_cpu_fallback: "GPU를 사용할 수 없어 CPU에서 처리했습니다.",
  ocr_tesseract_fallback: "기본 문자 인식 결과가 없어 Tesseract를 사용했습니다.",
  ocr_korean_v5: "한국어 PaddleOCR v5로 인식했습니다. 숫자와 표는 원본을 확인하세요.",
  ocr_text: "문자 인식(OCR) 결과입니다. 숫자와 표는 원본을 확인하세요.",
  ocr_empty: "글자를 인식하지 못한 이미지나 빈 쪽이 있습니다.",
  ocr_limit: "문자 인식 분량이나 처리 시간 한도에 도달했습니다. 파일을 나눠 첨부하세요.",
  ocr_busy: "문자 인식 요청이 많습니다. 잠시 후 다시 첨부하세요.",
  ocr_unavailable: "서버에서 문자 인식을 사용할 수 없습니다.",
  ocr_failed: "문자 인식에 실패한 부분이 있습니다. 더 선명한 원본을 첨부하세요.",
  archive_members_skipped: "압축 안의 미지원 형식이나 암호 파일은 제외했습니다.",
  archive_member_failed: "압축 안에 읽지 못한 파일이 있습니다. 개별 첨부해 확인하세요.",
  archive_member_partial: "압축 안에 일부만 읽은 문서가 있습니다.",
  archive_limit: "압축 해제 용량이나 항목 수가 한도를 넘었습니다. 나눠 첨부하세요.",
  invalid_archive_path: "압축 안에 잘못되거나 중복된 경로가 있습니다.",
  extraction_limit: "추출 한도를 넘었습니다. 나눠 첨부하세요.",
};

export function attachmentNotice(doc?: Doc) {
  if (!doc) return "";
  if (/\.(zip|pdf|png|jpe?g|webp)$/i.test(doc.name)) {
    const warnings: string[] = JSON.parse(doc.warnings);
    const info = warnings.filter(w => w !== "ocr_text" || !warnings.includes("ocr_korean_v5")).map(w => scanMessages[w]).filter(Boolean);
    if (warnings.includes("xlsx_display_cached_v1")) info.push("엑셀은 저장된 수식 결과만 읽으며 차트는 제외됩니다.");
    return info.join(" ") || (doc.status === "failed" ? "파일을 읽지 못했습니다. 형식과 암호 설정을 확인하세요." : "");
  }
  if (/\.(csv|tsv)$/i.test(doc.name) && doc.status !== "extracted") {
    const reason = doc.warnings.includes("table_encoding") ? "문자 인코딩을 읽지 못했습니다." : "파일 형식과 크기를 확인하세요.";
    return reason + " UTF-8과 CP949를 지원합니다. 엑셀에서 ‘다른 이름으로 저장 → CSV UTF-8’으로 저장한 뒤 다시 첨부하세요.";
  }
  if (!/\.xlsx$/i.test(doc.name)) return "";
  if (doc.status === "failed") return "엑셀 파일 형식과 크기를 확인한 뒤 다시 첨부하세요.";
  if (!doc.warnings.includes("xlsx_display_cached_v1")) return "이전 추출본입니다. 셀 표시 형식과 수식 저장값을 읽으려면 원본을 다시 첨부하세요. 차트는 제외됩니다.";
  return (doc.status === "partial" ? "일부만 읽었습니다. " : "") +
    "엑셀 수식은 저장된 결과만 읽으며 최신 여부는 확인할 수 없습니다. 일부 표시 형식과 차트는 지원하지 않습니다.";
}

export function fileStatus(doc: Doc) {
  const warnings: string[] = JSON.parse(doc.warnings);
  const visualOnly = doc.status === "partial" && /\.hwpx$/i.test(doc.name)
    && warnings.includes("visual_content_not_extracted")
    && warnings.every(w => ["visual_content_not_extracted", "preview_incomplete_body_used", "hwpx_detected_by_content"].includes(w));
  if (visualOnly) return {
    label: "본문 완료 · 그림 포함", state: "visual",
    detail: "본문과 표는 추출되었습니다. 그림·도형 등은 별도 시각자료이며, 지원되는 그림은 이미지 인식 모델에서 참고합니다.",
  };
  return {label: statusLabels[doc.status] ?? doc.status, state: doc.status, detail: attachmentNotice(doc) || warnings.join(", ")};
}

export type LibraryFilters={query:string;latest:boolean;space?:WorkspaceSelection};
type WorkspaceDraft=import("./onedit").DeskItem & {chat:string};
type Props = {
  resumeDraft?:(item:WorkspaceDraft)=>void;
  teams?:TeamClient;
  invites:boolean;
  invitations:ReturnType<typeof useInvitationCount>;
  conversationScope:string;
  discover:boolean;
  model:string;
  link?:TeamLink;
  share?:(d:Doc)=>void;
  filters: {current:LibraryFilters};
  docs: Doc[];
  selected: string[];
  blocked: boolean;
  web: boolean;
  directChat: boolean;
  editorOpen: boolean;
  spaces?: Space[];
  paged:boolean;
  revision:number;
  remember:(docs:Doc[])=>void;
  modelName: (id: string) => string | undefined;
  upload: (files:File[],workspace:string,progress:(items:UploadItem[])=>void,base?:Doc) => Promise<UploadItem[]>;
  attach: (id: string) => void;
  open?: (doc: Doc) => void;
  download: (doc: Doc) => void;
  permit: (id: string, enabled: boolean) => void;
  remove: (id: string) => void;
  read:VersionActions["read"];
  manage: (path: string, method: string, body?: unknown) => Promise<unknown>;
  children: ReactNode;
};

function histories(docs:Doc[]){
  const groups=new Map<string,Doc[]>();
  for(const d of docs){
    const key=d.newest??d.id;
    const group=groups.get(key);
    if(group)group.push(d);
    else groups.set(key,[d]);
  }
  return groups;
}



const FILE_DRAG = "application/x-galpi-workspace-file";
const fileWorkspace = (doc:Doc) => doc.workspace===undefined ? "" : doc.workspace;
type WorkspaceSelection = string | null | undefined;

export function FileLibrary(p: Props) {
  const [team,showTeam]=useState<Doc|true|undefined>((p.link||p.invites)&&p.teams?true:undefined);
  const [link,clearLink]=useState(p.link);
  const invitations=p.invitations.count;
  const { paged, spaces } = p;
  const [query, setQuery] = useState(p.filters.current.query);
  const [latest, setLatest] = useState(p.filters.current.latest);
  const [hintDocs,setHintDocs]=useState<Doc[]>([]);
  const [selectedSpace, setSelectedSpace] = useState<WorkspaceSelection>(p.filters.current.space);
  useEffect(()=>{p.filters.current={query,latest,space:selectedSpace};},[query,latest,selectedSpace,p.filters]);
  const [editing,setEditing] = useState<"create"|"rename">();
  const [title,setTitle] = useState("");
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const [notice,setNotice] = useState("");
  const [hints,setHints]=useState<Hint[]>([]);
  const hintRequest=useRef(0);
  const [progress,setProgress] = useState<UploadItem[]>([]);
  const [failures,setFailures] = useState<{items:UploadItem[];workspace:string;base?:Doc}>();
  const filePicker=useRef<HTMLInputElement>(null);
  const operation=useRef(false);
  const drag=useRef<string|null>(null);
  const [dropTarget,setDropTarget]=useState<string>();
  const active = spaces?.find(s=>s.name===selectedSpace);
  const scope = typeof selectedSpace==="string" && selectedSpace!=="" && !active ? undefined : selectedSpace;
  const term=query.trim();
  const page=useLibraryPages(p.read,paged,scope,term,latest,p.revision,true);
  const docs=paged?page.docs:p.docs;
  const scoped = scope===undefined ? docs : docs.filter(doc=>fileWorkspace(doc)===scope);
  function total(space?:WorkspaceSelection){
    return paged?page.total(space):histories(space===undefined?docs:docs.filter(d=>fileWorkspace(d)===space)).size;
  }
  const uploadScope=scope ?? "";
  const [drafts,setDrafts]=useState<WorkspaceDraft[]>([]);
  const recovery=!!p.resumeDraft&&!team;
  useEffect(()=>{
    if(!recovery)return;
    let active=true;
    p.read("/onedit/workspace-drafts","POST",{}).then(rows=>{
      if(active)setDrafts(rows as WorkspaceDraft[]);
    }).catch(()=>{if(active)setNotice("문서 임시본을 확인하지 못했습니다.");});
    return ()=>{active=false;};
  },[recovery,p.read,p.revision]);
  const blocked=p.blocked || busy;
  const canMove=!!spaces && !blocked && !p.editorOpen;
  const canUpload=!blocked && !p.web;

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
    showTeam(undefined);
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
      const grouped=(doc.editions??0)>1 || doc.newest && docs.some(d=>d.newest===doc.newest && d.id!==doc.id);
      if(grouped && !confirm("이 문서의 모든 버전을 함께 이동할까요?"))return;
      await p.manage("/files/"+doc.id+"/workspace","PUT",{workspace:to,previous:fileWorkspace(doc),
        historyToken:fileWorkspace(doc)===null?undefined:doc.historyToken});
      setNotice(doc.name+" · "+workspaceTitle(spaces,to)+" 이동 완료");
    });
  }
  function uploadFiles(files:File[],workspace:string,base?:Doc) {
    if(!files.length || !canUpload) return;
    void perform(async()=>{
      setFailures(undefined);
      setHints([]);
      const current=++hintRequest.current;
      try {
        const results=await p.upload(files,workspace,setProgress,base);
        const failed=results.filter(x=>x.error);
        if(failed.length) setFailures({items:failed,workspace,base});
        const added=results.filter(x=>x.id).length;
        page.apply(results);
        if(added && !base && paged) {
          const known=new Set(docs.map(d=>d.id));
          const ids=results.flatMap(x=>x.id && x.added!==false && !known.has(x.id)?[x.id]:[]);
          // Hints are optional and never block an upload or change a document.
          if(ids.length)void p.read("/account/library/suggestions","POST",{ids})
            .then(async list=>{
              const hints=list as Hint[];
              if(!hints.length || hintRequest.current!==current)return;
              const pairs=await p.read("/account/library/lookup","POST",{ids:hints.flatMap(h=>[h.id,h.other])}) as Doc[];
              if(hintRequest.current===current){setHintDocs(pairs);setHints(hints);}
            })
            .catch(()=>{ /* The manual picker remains available offline. */ });
        }
        if(added===1 && (results.some(i=>i.added===false)||docs.some(d=>d.id===results.find(i=>i.id)?.id)))setNotice("이미 저장된 파일입니다. 같은 내용은 다시 추가하지 않았습니다.");
        else if(added && base)setNotice("새 버전을 추가했습니다.");
        else if(added) setNotice(workspaceTitle(spaces,workspace)+"에 파일 "+added+"개 등록");
      } finally { setProgress([]); }
    });
  }
  const versions:VersionActions={
    read:p.read,
    add:(base,file)=>uploadFiles([file],base.workspace??"",base),
    change:(doc,action,others=[])=>void perform(async()=>{
      await p.manage("/files/"+doc.id+"/versions","POST",{action,token:doc.historyToken,
        others:Object.fromEntries(others.map(item=>[item.id,item.historyToken]))});
      setHints([]);
      setNotice(({confirm:"확정본으로 지정했습니다.",unconfirm:"확정을 해제했습니다.",
        restore:"이전 내용을 새 버전으로 복원했습니다.",split:"별도 문서로 분리했습니다.",
        merge:"한 문서로 묶었습니다."} as Record<string,string>)[action]);
    })
  };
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
  const {failed,loading}=page;
  const visible=Array.from(histories(scoped).values());
  const caption = failed ? "검색 실패" : term ? (p.teams&&scope===undefined?"개인 파일 ":"")+(latest?"최신 버전 검색 결과":"검색 결과") : "문서";

  function folder(name:WorkspaceSelection,label:string,count:number) {
    const key=name===undefined?"all":name===null?"original":"space:"+name;
    return <button key={key} type="button" className={"workspace-folder"+(!team&&scope===name?" selected":"")}
      aria-pressed={!team&&scope===name} data-workspace={typeof name==="string"?name:undefined}
      data-drag-over={dropTarget===key?"true":undefined} onClick={()=>{showTeam(undefined);clearLink(undefined);setSelectedSpace(name);setEditing(undefined);}}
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
        {folder(undefined,"내 파일 전체",total())}
        {folder("","기본 업무공간",total(""))}
        {spaces.map(s=>folder(s.name,s.title||s.name,total(s.name)))}
        {total(null)>0 && folder(null,"원래 대화만",total(null))}
      </div>
      {p.teams&&<button className={"workspace-folder team-nav"+(team?" selected":"")} aria-pressed={!!team}
        onClick={()=>{setEditing(undefined);showTeam(true);}}><Icon name="user" size={17}/>공유 업무공간
        {!team&&invitations>0&&<small aria-hidden="true">초대 {invitations}</small>}</button>}
      {!team&&<p className="workspace-rail-tip">파일을 다른 업무공간으로 끌어 이동할 수 있습니다.</p>}
    </nav>}
    {team&&p.teams?<Teams client={p.teams} invitations={p.invitations} link={link} publish={team===true?undefined:team} close={()=>{showTeam(undefined);clearLink(undefined);}}/>:
    <div className="workspace-files" onDragOver={e=>{if(e.dataTransfer.types.includes("Files"))dragOver(e,scope===null?null:uploadScope,"files");}}
      onDragLeave={e=>{if(!(e.relatedTarget instanceof Node)||!e.currentTarget.contains(e.relatedTarget))setDropTarget(undefined);}}
      onDrop={e=>{if(e.dataTransfer.types.includes("Files"))drop(e,scope===null?null:uploadScope);}} data-drag-over={dropTarget==="files"?"true":undefined}>
      {spaces && <div className="workspace-heading">
        <h3>{scope===undefined?"내 파일 전체":workspaceTitle(spaces,scope)}</h3>
        {active && <div className="workspace-heading-actions">
          <button className="icon-btn" aria-label="업무공간 이름 변경" title="업무공간 이름 변경" disabled={blocked} onClick={()=>editWorkspace("rename")}><Icon name="pen" size={17}/></button>
          <button className="icon-btn" aria-label="업무공간 삭제" title="업무공간 삭제" disabled={blocked} onClick={deleteWorkspace}><Icon name="trash" size={17}/></button>
        </div>}
      </div>}
      {active && <label className="workspace-discovery"><input type="checkbox" checked={active.discoverable} disabled={blocked}
        onChange={e=>{const enabled=e.target.checked;void perform(async()=>{await p.manage("/workspaces/discovery","PUT",{workspace:active.name,enabled});});}}/>기본 대화에서도 참조</label>}
      {!!error && <p className="workspace-feedback" role="alert">{error}</p>}
      {!!notice && <p className="workspace-feedback" role="status">{notice}</p>}
      {scope===undefined && drafts.length>0 && <details className="workspace-drafts">
        <summary>저장하지 않은 문서 {drafts.length}개</summary>
        {drafts.map(d=><button className="doc-line" key={d.slot} disabled={blocked} onClick={()=>p.resumeDraft?.(d)}>
          <Icon name="editor"/><span>{d.name}<small>{new Date(d.touched).toLocaleString("ko-KR")} · 임시본 복원</small></span>
        </button>)}
      </details>}
      <div className="file-toolbar">
        <div className="file-tools">
          {(!!total() || !!term || (p.teams && scope===undefined)) && paged && <div className="file-finder"><Icon name="search" size={18}/>
            <input type="search" aria-label="파일명 또는 본문 검색" placeholder="파일명 또는 본문 검색"
              maxLength={256} value={query} onChange={e=>setQuery(e.currentTarget.value)}/>
          </div>}
          <input type="file" aria-label="업무공간 파일 첨부" ref={filePicker} hidden multiple disabled={!canUpload||scope===null} onChange={e=>{
            const files=Array.from(e.currentTarget.files??[]);e.currentTarget.value="";uploadFiles(files,uploadScope);
          }}/>
          <button className="primary" disabled={!canUpload||scope===null} onClick={()=>filePicker.current?.click()}><Icon name="plus" size={17}/>파일 첨부</button>
        </div>
        <AttachmentFormats/>
        {(!!total() || !!term) && <div className="file-filters">
          <span role="status">{loading ? "검색 중…" : caption+" "+(term?visible.length+(page.more?"+":""):total(scope))+"개"}</span>
          {paged && term && <label><input type="checkbox" checked={latest} disabled={failed} onChange={e=>setLatest(e.target.checked)}/> 최신 버전만</label>}
        </div>}
      </div>
      {p.teams && paged && term && scope===undefined && <SharedHits key={JSON.stringify([term,latest])}
        client={p.teams} term={term} latest={latest} open={target=>{clearLink(target);showTeam(true);}}/>}
      {!!progress.length && <p role="status">파일 등록 중 · {progress.filter(i=>i.id||i.error).length}/{progress.length}</p>}
      {failures && <div role="alert" className="workspace-feedback">
        {failures.items.map((item,i)=><p key={i}>{item.file.name} · {item.error}</p>)}
        <button className="secondary" disabled={!canUpload} onClick={()=>uploadFiles(failures.items.map(i=>i.file),failures.workspace,failures.base)}>실패한 파일 다시 시도</button>
      </div>}
      {!term && !loading && !failed && !scoped.length && <div className="files-empty"><Icon name="folder" size={36}/>
        <strong>저장된 파일이 없습니다</strong><span>파일을 끌어 놓거나 첨부하세요.</span></div>}
      {failed && <p role="alert">검색에 실패했습니다. 검색어와 최신 버전 필터는 유지합니다. <button onClick={()=>page.next()}>다시 검색</button></p>}
      {!!term && !failed && !loading && !scoped.length && <div className="files-empty"><Icon name="search" size={32}/>
        <strong>{p.teams&&scope===undefined?"일치하는 개인 파일이 없습니다":"일치하는 파일이 없습니다"}</strong><button className="secondary" onClick={()=>{setQuery("");}}>현재 공간에서 검색어 지우기</button></div>}
      {!term && hints.length>0 && <VersionHints hints={hints} docs={hintDocs.filter(d=>scope===undefined||d.workspace===scope)}
        dismiss={hint=>setHints(all=>all.filter(h=>h!==hint))} disabled={blocked} change={versions.change}/>}
      {visible.map(history=><FileHistory key={history[0].historyToken??history[0].id} doc={history[0]} versions={versions}
        library={{...p,blocked,share:p.teams?d=>showTeam(d):undefined}} history={history} canMove={canMove} move={moveFile} dragStart={dragStart} dragEnd={clearDrag}/>)}
      {page.more && !failed && <button className="secondary" ref={page.marker} onClick={page.next}>다음 문서 보기</button>}
      {p.children}
    </div>}
  </section>;
}

function quickActions(p: Props, d: Doc) {
  return <>
    {p.open && /\.hwpx?$/i.test(d.name) &&
      <button className="icon-btn" title="온편집에서 열기" aria-label={"온편집에서 열기"+" · "+d.name+" v"+d.version} disabled={p.blocked || p.web}
        onClick={()=>{p.remember([d]);p.open?.(d);}}><Icon name="editor"/><span>온편집에서 열기</span></button>}
    <button className="icon-btn" title="원본 다운로드" aria-label={"원본 다운로드"+" · "+d.name+" v"+d.version}
      onClick={()=>p.download(d)}><Icon name="download"/><span>원본 다운로드</span></button>
  </>;
}

type Row = {doc: Doc; versions:VersionActions; library: Props; canMove:boolean;
  move:(doc:Doc,space:string)=>void; dragStart:(event:DragEvent,doc:Doc)=>void; dragEnd:()=>void};

function FileHistory({history:initial,...props}:Row & {history:Doc[]}){
  const [rows,setRows]=useState<Doc[]>();
  const [error,setError]=useState("");
  const history=rows??initial;
  const [expanded,setExpanded]=useState(false);
  const [comparing,setComparing]=useState(false);
  const d=props.doc;
  const count=d.editions??history.length;
  const multiple=count>1;
  const read=props.versions.read;
  useEffect(()=>{
    if(!expanded || rows || !props.library.paged)return;
    let active=true;
    setError("");
    read("/files/"+d.id+"/versions","GET",undefined).then(value=>{
      if(!active)return;
      const docs=value as Doc[];
      if(docs[0]?.historyToken!==d.historyToken)setError("버전이 바뀌었습니다. 업무공간을 다시 열어 주세요.");
      else setRows(docs);
    }).catch(()=>{if(active)setError("버전을 불러오지 못했습니다. 접었다가 다시 펼쳐 주세요.");});
    return ()=>{active=false;};
  },[expanded,rows,read,d.id,d.historyToken,props.library.paged]);
  return <div className="file-history">
    <FileRow key={d.id} {...props} history={history}>
      {multiple && d.id===d.newest && !expanded && !d.final && (d.confirmed || history.some(row=>row.final)) && <small>이전 버전 확정</small>}
      {multiple && <button className="version-toggle" aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}>
        버전 {count}개<Icon name={expanded?"up":"down"} size={13}/>
      </button>}
    </FileRow>
    {expanded && multiple && <div className="version-list">
      {error && <p role="alert">{error}</p>}
      {!error && history.length<count && <p role="status">버전 불러오는 중…</p>}
      {d.historyToken && history.length===count && <div className="version-review">
        <button className="version-toggle" aria-expanded={comparing}
          onClick={()=>setComparing(!comparing)}>{comparing?"비교 닫기":"변경 내용 비교"}</button>
        {comparing && <Comparison history={history} read={props.versions.read}/>}
      </div>}
      {history.map(item=>item.id!==d.id && <FileRow key={item.id} {...props} doc={item} history={history}
        canMove={false}/>)}
    </div>}
  </div>;
}

function referenceHint(p:Props,d:Doc,index?:FileIndex){
  if(p.web||(!d.approved&&!d.pending)||(index?.model&&index.model!==p.model))
    return "현재 대화에서는 이 파일을 참조할 수 없습니다.";
  if(p.selected.includes(d.id))return "이번 질문에 첨부한 파일입니다.";
  if(d.workspace===null)return "처음 첨부한 대화에서만 참조할 수 있습니다.";
  if(d.pending)return "이 파일을 질문에 첨부하면 사용할 수 있습니다.";
  if(!["extracted","partial"].includes(d.status))return "검색할 본문이 없습니다.";
  const space=fileWorkspace(d);
  const allowed=space===p.conversationScope||(!p.conversationScope&&p.discover&&p.spaces?.some(s=>s.name===space&&s.discoverable));
  return allowed?"현재 대화에서 필요할 때 검색할 수 있습니다.":"현재 대화의 자동 검색 범위에 포함되지 않습니다.";
}

const FileRow = memo(function FileRow({doc:d, library:p, canMove, move, dragStart, dragEnd, history, children, versions}:
    Row & {history:Doc[];children?:ReactNode}) {
  // Load index details only when opened.
  const [index,setIndex]=useState<FileIndex>();
  const multiple=(d.editions??history.length)>1;
  const [visited, setVisited] = useState(false);
  const attached = p.selected.includes(d.id);
  const label = attached ? "첨부됨" : "대화에 첨부";
  const {label:status, detail} = fileStatus(d);
  const subtitle = p.paged && !d.approved && !d.pending ? "모델 사용 차단됨" :
    d.status !== "extracted" ? status : d.pending ? "첨부 시 사용" : d.approved ? "자동 참조" : status;
  return <div className="data-row file-entry">
    <div className="file-line" draggable={canMove} onDragStart={e=>dragStart(e,d)} onDragEnd={dragEnd}>
      <span className="file-kind" aria-hidden="true">
        {d.name.match(/\.([a-z0-9]{1,5})$/i)?.[1].toUpperCase() ?? <Icon name="file"/>}</span>
      <div className="file-caption">
        <b title={d.name}>{d.name}</b>
        <div className="file-caption-meta">
          {children}
          {d.final && <span className="version-final">확정본</span>}
          {multiple && <small>{d.newest===d.id?"최신":(d.position??history.length-history.indexOf(d))+"번째"} · {d.created && new Date(d.created*1000).toLocaleString("ko-KR",{dateStyle:"short",timeStyle:"short"})}</small>}
          {multiple && d.approved && d.status==="extracted" && p.spaces && d.workspace &&
            <small>{workspaceTitle(p.spaces,d.workspace)}</small>}
          {(!multiple || !d.approved || d.status!=="extracted") && <small>{subtitle}{p.spaces && " · "+workspaceTitle(p.spaces,fileWorkspace(d))}</small>}
        </div>
      </div>
      <div className="file-quick">
        {quickActions(p,d)}
        <button className="file-attach" aria-label={label+" · "+d.name+" v"+d.version} title={d.name+" · "+label}
          disabled={p.blocked || p.web || attached || (!d.approved && !(p.directChat && d.pending))}
          onClick={()=>{p.remember([d]);p.attach(d.id);}}><Icon name={attached ? "check" : "clip"} size={17}/>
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
        if(p.paged)void p.read("/files/"+d.id+"/index","GET",undefined)
          .then(value=>setIndex(value as FileIndex)).catch(()=>setIndex(undefined));
      }
    }}>
      <summary className="icon-btn" title="상세 정보 및 관리" aria-label={d.name+" 상세 정보 및 관리"}>
        <Icon name="dots"/></summary>
      {visited && <div className="file-inspector">
        <div className="mobile-file-tools">{quickActions(p,d)}</div>
        <b>{d.name}</b> <small>{status}{d.restored?" · 이전 버전 복원":d.saved?" · 온편집 저장":""}</small>
        {p.paged && <small className="account-index">
          {index && <>
            {index.origin && p.modelName(index.origin)+" 원본 · "}
            {index.editions>1 && (index.newest===d.id ? "최신 버전 · " : "이전 버전 · ")}
            {!index.total ? "본문 색인 없음" : index.ready===index.total ? "키워드·의미 검색" :
              index.ready ? "의미 색인 "+index.ready+"/"+index.total : "키워드 검색"} · {index.total}개 구간
            {index.model && " · "+p.modelName(index.model)+"만 허용"}{" · "}
          </>}
          {referenceHint(p,d,index)}
        </small>}
        <small className="warnings">{detail}</small>
        {d.historyToken && d.workspace!==null && <VersionTools doc={d} history={history}
          disabled={p.blocked} allowUpload={!p.web} {...versions}/>}
        {p.spaces && (!d.newest || d.newest===d.id) && <label className="file-workspace-move">업무공간 이동
          <select aria-label={d.name+" 업무공간 이동"} disabled={!canMove} value={fileWorkspace(d)??"__original_only__"}
            onChange={e=>move(d,e.target.value)}>
            {fileWorkspace(d)===null && <option value="__original_only__" disabled>원래 대화만</option>}
            <WorkspaceOptions spaces={p.spaces}/>
          </select></label>}
        <div className="data-actions">
          {p.share&&<button disabled={p.blocked} onClick={()=>p.share?.(d)}>팀에 공유</button>}
          {p.directChat ? <button disabled={p.blocked} onClick={()=>p.permit(d.id,(!d.approved && !(p.directChat && d.pending)))}>
            {(!d.approved && !(p.directChat && d.pending)) ? "사용 차단 해제" : "대화에서 사용 차단"}
          </button> : <label><input type="checkbox" checked={!!d.approved} disabled={p.blocked}
            onChange={e=>p.permit(d.id,e.target.checked)}/>전송 허용</label>}
          <button className="danger" disabled={p.blocked} onClick={()=>{
            if (window.confirm("이 버전만 삭제할까요? 이전 대화에서도 원본을 열 수 없게 됩니다.")) p.remove(d.id);
          }}>{multiple?"이 버전 삭제":"자료 삭제"}</button>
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
