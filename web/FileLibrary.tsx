import { attachmentNotice } from "./attachmentNotice";
export { attachmentNotice };
import { memo, useEffect, useRef, useState, type DragEvent, type ReactNode } from "react";
import type { Doc, FileIndex } from "./chatTypes";
import {bindShare,LinkInvite,Teams,SharedHits,type TeamClient,type TeamLink,type useInvitationCount} from "./Teams";
import { Icon, Modal, Popover } from "./ui";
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
      <p>이미지 파일과 글자가 없거나 큰 스캔 이미지가 포함된 PDF 쪽은 한글·영어 문자 인식(OCR)을 사용합니다. 스캔 PDF는 첫 인식 후 남은 쪽을 순차 처리합니다. ZIP 안에서는 최대 20쪽 또는 이미지 20장까지 합산합니다. 숫자와 표는 원본을 확인하세요.</p>
    </div>
  </details>;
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
  return {label: statusLabels[doc.status] ?? doc.status, state: doc.status, detail: attachmentNotice(doc) || (warnings.length?"일부 내용은 원본 파일에서 확인하세요.":"")};
}

export type LibraryFilters={query:string;latest:boolean;space?:WorkspaceSelection};
type WorkspaceDraft=import("./onedit").DeskItem & {chat:string};
type Props = {
  resumeDraft?:(item:WorkspaceDraft)=>void;
  teams?:TeamClient;
  team:boolean|Doc;
  switchLibrary:(view:boolean|Doc,link?:TeamLink)=>void;
  picking?:boolean;
  invitations:ReturnType<typeof useInvitationCount>;
  conversationScope:string;
  discover:boolean;
  model:string;
  link?:TeamLink;
  invite?:(d:Doc)=>void;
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



const SPACE_DRAG = "application/x-galpi-workspace-order";
const FILE_DRAG = "application/x-galpi-workspace-file";
const fileWorkspace = (doc:Doc) => doc.workspace===undefined ? "" : doc.workspace;
type WorkspaceSelection = string | null | undefined;

export function FileLibrary(p: Props) {
  const {team}=p;
  const { paged, spaces } = p;
  const [query, setQuery] = useState(p.filters.current.query);
  const [latest, setLatest] = useState(p.filters.current.latest);
  const [hintDocs,setHintDocs]=useState<Doc[]>([]);
  const [selectedSpace, setSelectedSpace] = useState<WorkspaceSelection>(p.filters.current.space);
  useEffect(()=>{p.filters.current={query,latest,space:selectedSpace};},[query,latest,selectedSpace,p.filters]);
  const [editing,setEditing] = useState<"create"|"rename">();
  const [parent,setParent]=useState<Space>();
  const [collapsed,fold]=useState(new Set<string>());
  const [inviting,setInviting]=useState<Doc>();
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
  const [menu,setMenu]=useState<{space:Space;anchor:HTMLButtonElement}>();
  const movingSpace=useRef("");
  const [placement,place]=useState<{name:string;after:boolean}>();
  const drag=useRef<string|null>(null);
  const [dropTarget,setDropTarget]=useState<string>();
  const active = spaces?.find(s=>s.name===selectedSpace);
  const scope = typeof selectedSpace==="string" && selectedSpace!=="" && !active ? undefined : selectedSpace;
  const term=query.trim();
  const page=useLibraryPages(p.read,paged&&!team,scope,term,latest,p.revision,true);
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
  function editWorkspace(kind:"create"|"rename", space?:Space) {
    setParent(kind==="create"?space:undefined);
    if(kind==="create" && space)fold(old=>{
      const next=new Set(old);
      next.delete(space.name);
      return next;
    });
    if(space)setSelectedSpace(space.name);
    setTitle(kind==="rename"&&space ? space.title||space.name : "");
    setEditing(kind);
    setError("");
  }
  function persistWorkspace() {
    if(!title.trim() || !editing) return;
    void perform(async()=>{
      const value = await p.manage("/workspaces",editing==="create"?"POST":"PUT",
        editing==="create"?{title,parent:parent?.name}:{workspace:active?.name,title}) as Space;
      if(parent)fold(old=>{const next=new Set(old);next.delete(parent.name);return next;});
      setSelectedSpace(value.name);
      setEditing(undefined);
    });
  }
  function deleteWorkspace(space:Space) {
    if(spaces?.some(s=>s.parent===space.name)){setError("하위 업무공간이 남아 있어 삭제할 수 없습니다.");return;}
    if(!confirm(`‘${space.title||space.name}’ 업무공간을 삭제할까요? 연결된 파일·대화·기억이 있으면 삭제되지 않습니다.`)) return;
    void perform(async()=>{
      await p.manage("/workspaces","DELETE",{workspace:space.name});
      if(selectedSpace===space.name){setSelectedSpace(undefined);setEditing(undefined);}
    });
  }
  function moveFile(doc:Doc,to:string) {
    if(!canMove || fileWorkspace(doc)===to) return;
    void perform(async()=>{
      const grouped=(doc.editions??0)>1 || doc.newest && docs.some(d=>d.newest===doc.newest && d.id!==doc.id);
      if(doc.sharedTeam){setError("공유 관리에서 공유를 종료한 후 이동하세요.");return;}
      if(spaces?.some(s=>s.name===to&&s.shared)&&!confirm("옮기는 파일의 최신본과 이후 버전을 업무공간 구성원에게 공유할까요?"))return;
      if(grouped && !confirm("이 문서의 모든 버전을 함께 이동할까요?"))return;
      await p.manage("/files/"+doc.id+"/workspace","PUT",{workspace:to,previous:fileWorkspace(doc),
        historyToken:fileWorkspace(doc)===null?undefined:doc.historyToken});
      setNotice(doc.name+" · "+workspaceTitle(spaces,to)+" 이동 완료");
    });
  }
  function invite(payload:{source:string}|{workspace:string}){
    const client=p.teams;
    if(client)void perform(async()=>{p.switchLibrary(true,await bindShare(client,payload));});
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
    if(event.dataTransfer.types.includes(SPACE_DRAG))return;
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

  function reorder(workspace:string,anchor:string,after:boolean) {
    if(blocked || !workspace || workspace===anchor)return;
    if(spaces?.find(s=>s.name===workspace)?.parent!==spaces?.find(s=>s.name===anchor)?.parent){
      setError("같은 단계의 업무공간끼리 순서를 바꿀 수 있습니다.");return;
    }
    void perform(async()=>{await p.manage("/workspaces/order","PUT",{workspace,anchor,after});});
  }
  const children=new Map<string,Space[]>();
  for(const space of spaces??[]){
    const key=space.parent??"";
    if(!children.has(key))children.set(key,[]);
    children.get(key)!.push(space);
  }
  function nameForm(depth:number) {
    return editing && <form className="workspace-name-form" style={parent?{marginLeft:Math.min(depth,6)*15}:undefined} onSubmit={e=>{e.preventDefault();persistWorkspace();}}>
        {parent&&<small>공유 권한은 별도로 설정합니다.</small>}
        <label>업무공간 이름<input aria-label="업무공간 이름" autoFocus required maxLength={200} value={title} onChange={e=>setTitle(e.target.value)} disabled={blocked}/></label>
        <div><button className="secondary" type="button" disabled={blocked} onClick={()=>setEditing(undefined)}>취소</button>
          <button className="primary" type="submit" disabled={blocked||!title.trim()}> {editing==="create"?"만들기":"저장"}</button></div>
      </form>;
  }
  function tree(key="",depth=0):ReactNode{
    return children.get(key)?.map(s=><div key={s.name}>
      {folder(s.name,s.title||s.name,total(s.name),s,depth)}
      {parent?.name===s.name && nameForm(depth+1)}
      {!collapsed.has(s.name)&&tree(s.name,depth+1)}
    </div>);
  }
  function folder(name:WorkspaceSelection,label:string,count:number,space?:Space,depth=0) {
    const key=name===undefined?"all":name===null?"original":"space:"+name;
    const icon=name===undefined?"file":space?.shared?"people":"folder";
    const button=<button key={key} type="button" className={"workspace-folder"+(scope===name?" selected":"")}
      data-icon={icon}
      aria-pressed={scope===name} data-workspace={typeof name==="string"?name:undefined}
      data-drag-over={dropTarget===key?"true":undefined} onClick={()=>{setSelectedSpace(name);setEditing(undefined);}}
      onDragOver={e=>dragOver(e,name,key)} onDragLeave={()=>setDropTarget(undefined)} onDrop={e=>drop(e,name)}>
      <Icon name={icon} size={17}/><span title={label}>{label}</span><small>{count}</small>
    </button>;
    if(!space)return button;
    function position(e:DragEvent){
      const r=e.currentTarget.getBoundingClientRect();
      const horizontal=getComputedStyle(e.currentTarget.parentElement!).flexDirection==="row";
      return horizontal?e.clientX>=r.left+r.width/2:e.clientY>=r.top+r.height/2;
    }
    return <div key={key} className="space-row" style={{paddingLeft:Math.min(depth,6)*15}} draggable={!blocked}
      data-placement={placement?.name===space.name?(placement.after?"after":"before"):undefined}
      onDragStart={e=>{
        movingSpace.current=space.name;
        e.dataTransfer.setData(SPACE_DRAG,space.name);
        e.dataTransfer.effectAllowed="move";
      }}
      onDragOver={e=>{
        if(!movingSpace.current||!e.dataTransfer.types.includes(SPACE_DRAG))return;
        e.preventDefault();e.stopPropagation();
        place({name:space.name,after:position(e)});
      }}
      onDragEnd={()=>{movingSpace.current="";place(undefined);}}
      onDrop={e=>{
        if(!movingSpace.current||e.dataTransfer.getData(SPACE_DRAG)!==movingSpace.current)return;
        e.preventDefault();e.stopPropagation();
        reorder(movingSpace.current,space.name,position(e));
        movingSpace.current="";place(undefined);
      }}>
      {children.has(space.name)?<button className="tree-toggle" aria-label={label+(collapsed.has(space.name)?" 펼치기":" 접기")}
        aria-expanded={!collapsed.has(space.name)} onClick={()=>fold(old=>{
          const next=new Set(old);if(!next.delete(space.name))next.add(space.name);return next;
        })}><Icon name={collapsed.has(space.name)?"right":"down"} size={14}/></button>:<span className="tree-toggle"/>}
      {button}
      <button className="icon-btn space-more" aria-label={label+" 옵션"} aria-expanded={menu?.space.name===space.name}
        disabled={blocked} onClick={e=>setMenu(menu?.space.name===space.name?undefined:{space,anchor:e.currentTarget})}>
        <Icon name="dots" size={16}/></button>
    </div>;
  }
  const siblings=children.get(menu?.space.parent??"")??[];
  const menuIndex=siblings.findIndex(s=>s.name===menu?.space.name);
  return <section id="library" className={spaces&&!team?"workspace-library":undefined}>
    {spaces && !team && <nav className="workspace-rail" aria-label="업무공간 관리">
      <div className="workspace-views" role="group" aria-label="파일 보기">
        {folder(undefined,"모든 파일",total())}
        {folder("","미분류",total(""))}
        {total(null)>0 && folder(null,"원래 대화만",total(null))}
      </div>
      <div className="workspace-rail-head"><b>내 업무공간</b>
        <button className="icon-btn" aria-label="새 업무공간" title="새 업무공간" disabled={blocked} onClick={()=>editWorkspace("create")}><Icon name="plus"/></button></div>
      {!parent && nameForm(0)}
      <div className="workspace-folders">{tree()}</div>
      {menu&&menuIndex>=0&&<Popover anchor={menu.anchor} label="업무공간 옵션" close={()=>setMenu(undefined)}>
        <button onClick={()=>editWorkspace("create",menu.space)}><Icon name="plus" size={16}/>하위 업무공간 만들기</button>
        <button onClick={()=>editWorkspace("rename",menu.space)}><Icon name="pen" size={16}/>이름 변경</button>
        {siblings.length>1&&<>
          <button disabled={menuIndex===0} onClick={()=>reorder(menu.space.name,siblings[menuIndex-1].name,false)}><Icon name="up"/>위로 이동</button>
          <button disabled={menuIndex===siblings.length-1} onClick={()=>reorder(menu.space.name,siblings[menuIndex+1].name,true)}><Icon name="down"/>아래로 이동</button>
        </>}
        <button className="danger" onClick={()=>deleteWorkspace(menu.space)}><Icon name="trash" size={16}/>삭제</button>
      </Popover>}
      <p className="workspace-rail-tip">업무공간을 끌어 순서를 바꾸거나 파일을 끌어 옮기세요.</p>
    </nav>}
    {team&&p.teams?<Teams client={p.teams} invitations={p.invitations} link={p.link} publish={team===true?undefined:team}/>:
    <div className="workspace-files" onDragOver={e=>{if(e.dataTransfer.types.includes("Files"))dragOver(e,scope===null?null:uploadScope,"files");}}
      onDragLeave={e=>{if(!(e.relatedTarget instanceof Node)||!e.currentTarget.contains(e.relatedTarget))setDropTarget(undefined);}}
      onDrop={e=>{if(e.dataTransfer.types.includes("Files"))drop(e,scope===null?null:uploadScope);}} data-drag-over={dropTarget==="files"?"true":undefined}>
      {spaces && <div className="workspace-heading">
        <h3>{scope===undefined?"모든 파일":workspaceTitle(spaces,scope)}</h3>
        {active&&p.teams&&<button className="secondary" disabled={blocked} onClick={()=>invite({workspace:active.name})}><Icon name="people" size={16}/>{active.shared?"공유 관리":"업무공간 초대"}</button>}
      </div>}
      {active?.shared&&<p className="workspace-feedback">새로 올리는 파일도 이 업무공간 구성원에게 공유됩니다.</p>}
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
          <button className="primary" disabled={!canUpload||scope===null} onClick={()=>filePicker.current?.click()}><Icon name="plus" size={17}/>파일 올리기</button>
        </div>
        <AttachmentFormats/>
        {(!!total() || !!term) && <div className="file-filters">
          <span role="status">{p.teams&&paged&&term&&scope===undefined?caption:loading ? "검색 중…" : caption+" "+(term?visible.length+(page.more?"+":""):total(scope))+"개"}</span>
          {paged && term && <label><input type="checkbox" checked={latest} disabled={failed} onChange={e=>setLatest(e.target.checked)}/> 최신 버전만</label>}
        </div>}
      </div>
      {p.teams && paged && term && scope===undefined && <SharedHits key={JSON.stringify([term,latest])}
        clear={()=>setQuery("")} personal={loading||failed?undefined:visible.length+(page.more?"+":"")} client={p.teams} term={term} latest={latest} open={target=>p.switchLibrary(true,target)}/>}
      {!!progress.length && <p role="status">파일 등록 중 · {progress.filter(i=>i.id||i.error).length}/{progress.length}</p>}
      {failures && <div role="alert" className="workspace-feedback">
        {failures.items.map((item,i)=><p key={i}>{item.file.name} · {item.error}</p>)}
        <button className="secondary" disabled={!canUpload} onClick={()=>uploadFiles(failures.items.map(i=>i.file),failures.workspace,failures.base)}>실패한 파일 다시 시도</button>
      </div>}
      {!term && !loading && !failed && !scoped.length && <div className="files-empty"><Icon name="folder" size={36}/>
        <strong>저장된 파일이 없습니다</strong><span>파일을 끌어 놓거나 첨부하세요.</span></div>}
      {failed && <p role="alert">검색에 실패했습니다. 검색어와 최신 버전 필터는 유지합니다. <button onClick={()=>page.next()}>다시 검색</button></p>}
      {!!term && !(p.teams&&paged&&scope===undefined) && !failed && !loading && !scoped.length && <div className="files-empty"><Icon name="search" size={32}/>
        <strong>일치하는 파일이 없습니다</strong><button className="secondary" onClick={()=>{setQuery("");}}>현재 공간에서 검색어 지우기</button></div>}
      {!term && hints.length>0 && <VersionHints hints={hints} docs={hintDocs.filter(d=>scope===undefined||d.workspace===scope)}
        dismiss={hint=>setHints(all=>all.filter(h=>h!==hint))} disabled={blocked} change={versions.change}/>}
      {inviting&&p.teams&&<Modal title="공동편집 초대" close={()=>{if(!blocked){setInviting(undefined);setError("");}}}>
        <form className="panel-body team-panel" onSubmit={e=>{
          e.preventDefault();
          const fields=new FormData(e.currentTarget);
          void perform(async()=>{
            const target=await bindShare(p.teams!,{source:inviting.id,invitation:{email:String(fields.get("email")),role:String(fields.get("role"))}});
            setInviting(undefined);p.switchLibrary(true,target);
          });
        }}>
          <b>{inviting.name}</b>
          <p>이 파일과 이후 저장본만 공유됩니다. 같은 업무공간의 다른 파일은 공개되지 않습니다.</p>
          <div className="team-bar">
            <input data-initial-focus required type="email" name="email" aria-label="초대할 이메일" placeholder="가입한 이메일 주소"/>
            <select name="role" aria-label="초대 권한" defaultValue="edit">
              <option value="edit">편집자 · 문서 수정</option><option value="view">열람자 · 보기 및 다운로드</option>
            </select>
            <button className="primary" disabled={blocked}>파일에 초대</button>
          </div>
          {error&&<p role="alert">{error}</p>}
          <LinkInvite client={p.teams} source={inviting.id}/>
        </form>
      </Modal>}
      {visible.map(history=><FileHistory key={history[0].historyToken??history[0].id} doc={history[0]} versions={versions}
        library={{...p,blocked,invite:p.teams?d=>d.sharedTeam?p.switchLibrary(true,{team:d.sharedTeam,doc:"",source:""}):setInviting(d):undefined,share:p.teams?d=>p.switchLibrary(d):undefined}} history={history} canMove={canMove} move={moveFile} dragStart={dragStart} dragEnd={clearDrag}/>)}
      {page.more && !failed && <button className="secondary" ref={page.marker} onClick={page.next}>다음 문서 보기</button>}
      {p.children}
    </div>}
  </section>;
}

function openFile(p:Props,d:Doc) {
  if(!p.open || p.blocked || p.web)return;
  p.remember([d]);
  p.open(d);
}

function quickActions(p: Props, d: Doc) {
  return <>
    {p.open && /\.hwpx?$/i.test(d.name) &&
      <button className="icon-btn file-open" title="온편집에서 열기" aria-label={"온편집에서 열기"+" · "+d.name+" v"+d.version} disabled={p.blocked || p.web}
        onClick={()=>openFile(p,d)}><Icon name="editor"/></button>}
    {p.invite&&(!d.newest||d.newest===d.id)&&d.workspace!==null&&<button className="icon-btn file-collab" title="공동편집" aria-label={"공동편집 · "+d.name}
      disabled={p.blocked} onClick={()=>p.invite?.(d)}><Icon name="people" size={17}/></button>}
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
  const dragged=useRef(false);
  // Load index details only when opened.
  const [index,setIndex]=useState<FileIndex>();
  const [inspecting,setInspecting]=useState(false);
  useEffect(()=>{
    if(!inspecting || !index?.scan?.remaining)return;
    const id=setTimeout(()=>{
      void p.read("/files/"+d.id+"/index","GET",undefined).then(value=>{
        const next=value as FileIndex;
        setIndex(next);
        if(!next.scan?.remaining)return p.read("/account/library/lookup","POST",{ids:[d.id]}).then(rows=>p.remember(rows as Doc[]));
      }).catch(()=>setIndex(undefined));
    },4000);
    return ()=>clearTimeout(id);
  },[inspecting,index,d.id,p.read,p.remember]);
  const multiple=(d.editions??history.length)>1;
  const [tool,selectTool]=useState<"version"|"info"|"move">();
  const toggleTool=(next:typeof tool)=>selectTool(old=>old===next?undefined:next);
  const attached = p.selected.includes(d.id);
  const label = attached ? "첨부됨" : "대화에 첨부";
  const {label:status, detail} = fileStatus(d);
  const subtitle = p.paged && !d.approved && !d.pending ? "모델 사용 차단됨" :
    d.status !== "extracted" ? status : d.pending ? "첨부 시 사용" : d.approved ? "AI 검색가능" : status;
  return <div className="data-row file-entry">
    <div className="file-line" draggable={canMove} onDragStart={e=>{dragged.current=true;dragStart(e,d);}} onDragEnd={dragEnd}>
      <span className="file-kind" aria-hidden="true">
        {d.name.match(/\.([a-z0-9]{1,5})$/i)?.[1].toUpperCase() ?? <Icon name="file"/>}</span>
      <div className="file-caption">
        {p.open && /\.hwpx?$/i.test(d.name) ?
          <button type="button" className="file-title-open" disabled={p.blocked||p.web}
            onPointerDown={()=>{dragged.current=false;}}
            onClick={ev=>{if(!ev.detail||!dragged.current)openFile(p,d);}}>
            <b title={d.name}>{d.name}</b>
          </button> : <b title={d.name}>{d.name}</b>}
        <div className="file-caption-meta">
          {children}
          {d.sharedTeam&&<button className="team-link" onClick={()=>p.switchLibrary(true,{team:d.sharedTeam!,doc:"",source:""})}>공동작업 열기</button>}
          {d.final && <span className="version-final">확정본</span>}
          {multiple && <small>{d.newest===d.id?"최신본":"이전 버전"} · {d.created && new Date(d.created*1000).toLocaleString("ko-KR",{dateStyle:"short",timeStyle:"short"})}</small>}
          <small>{p.spaces && workspaceTitle(p.spaces,fileWorkspace(d))+" · "}v{d.version} · {subtitle}</small>
        </div>
      </div>
      <div className={p.picking?"file-quick picking":"file-quick"}>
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
      setInspecting(e.currentTarget.open);
      if (e.currentTarget.open) {
        selectTool(undefined);
        if(p.paged)void p.read("/files/"+d.id+"/index","GET",undefined)
          .then(value=>setIndex(value as FileIndex)).catch(()=>setIndex(undefined));
      }
    }}>
      <summary className="icon-btn" title="상세 정보 및 관리" aria-label={d.name+" 상세 정보 및 관리"}>
        <Icon name="dots"/></summary>
      {inspecting && <div className="file-inspector">
        <div className="mobile-file-tools">{quickActions(p,d)}</div>
        <div className="file-actions">
          {d.historyToken && d.workspace!==null && <button aria-expanded={tool==="version"} onClick={()=>toggleTool("version")}>버전 관리</button>}
          {p.spaces && (!d.newest || d.newest===d.id) && <button aria-expanded={tool==="move"} onClick={()=>toggleTool("move")}>이동</button>}
          {p.share&&<button disabled={p.blocked} onClick={()=>p.share?.(d)}>팀 공간에 복사</button>}
          <button aria-expanded={tool==="info"} onClick={()=>toggleTool("info")}>파일 정보</button>
          <button className="danger" disabled={p.blocked} onClick={()=>{
            if (window.confirm("이 버전만 삭제할까요? 이전 대화에서도 원본을 열 수 없게 됩니다.")) p.remove(d.id);
          }}>{multiple?"이 버전 삭제":"삭제"}</button>
        </div>
        {tool==="info"&&<>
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
        <div className="data-actions">
          {p.directChat ? <button disabled={p.blocked} onClick={()=>p.permit(d.id,(!d.approved && !(p.directChat && d.pending)))}>
            {(!d.approved && !(p.directChat && d.pending)) ? "사용 차단 해제" : "대화에서 사용 차단"}
          </button> : <label><input type="checkbox" checked={!!d.approved} disabled={p.blocked}
            onChange={e=>p.permit(d.id,e.target.checked)}/>전송 허용</label>}
        </div></>}
        {!!index?.scan?.remaining && <small role="status">문자 인식 중 · {index.scan.remaining}쪽 남음</small>}
        {!!index?.scan?.failed && !index.scan.remaining && <div>
          인식하지 못한 쪽 {index.scan.pages.join(", ")}{index.scan.failed>20?" 외 "+(index.scan.failed-20)+"쪽":""}
          <button disabled={p.blocked||!d.approved} onClick={()=>void p.manage("/files/"+d.id+"/ocr","POST")
            .then(()=>p.read("/files/"+d.id+"/index","GET",undefined)).then(v=>setIndex(v as FileIndex))
            .catch(()=>setIndex(undefined))}>실패한 쪽만 다시 읽기</button>
        </div>}
        {tool==="version" && d.historyToken && d.workspace!==null && <VersionTools doc={d} history={history}
          disabled={p.blocked} allowUpload={!p.web} {...versions}/>}
        {tool==="move" && p.spaces && (!d.newest || d.newest===d.id) && <label className="file-workspace-move">업무공간 이동
          <select aria-label={d.name+" 업무공간 이동"} disabled={!canMove} value={fileWorkspace(d)??"__original_only__"}
            onChange={e=>move(d,e.target.value)}>
            {fileWorkspace(d)===null && <option value="__original_only__" disabled>원래 대화만</option>}
            <WorkspaceOptions spaces={p.spaces}/>
          </select></label>}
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
