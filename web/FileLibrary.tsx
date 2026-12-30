import {fileScopeIssue} from "./composerDraft";
import {localTime} from "./versionLabel";
import {WorkspaceNote,type NoteTask} from "./WorkspaceNote";
import "./workHub.css";
import type {RecentDocument} from "./sidebar";
import { FileIcon } from "./FileIcon";
import { RecoveryDetails } from "./DraftRecovery";
import { attachmentNotice } from "./attachmentNotice";
export { attachmentNotice };
import { memo, useLayoutEffect, useEffect, useRef, useState, type DragEvent, type ReactNode } from "react";
import type { Doc, FileIndex } from "./chatTypes";
import {request,bindShare,MemberPicker,invitationFields,LinkInvite,Teams,SharedHits,type TeamClient,type TeamLink,type useInvitationCount} from "./Teams";
import { Icon, Modal, Popover } from "./ui";
import { WorkspaceOptions, workspaceTitle, type Space } from "./workspace";
import { useVersionFeedback, VersionTools, VersionHints, Comparison, type Hint, type VersionActions } from "./Versions";
import {collectionRole,useLibraryPages,type LibraryHit} from "./libraryPages";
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
  if (doc.status==="empty" && /\.hwpx$/i.test(doc.name) && warnings.every(w=>w==="no_extractable_text"))
    return {label:"빈 문서",state:"empty",detail:""};
  const visualOnly = doc.status === "partial" && /\.hwpx$/i.test(doc.name)
    && warnings.includes("visual_content_not_extracted")
    && warnings.every(w => ["visual_content_not_extracted", "preview_incomplete_body_used", "hwpx_detected_by_content"].includes(w));
  if (visualOnly) return {
    label: "본문 완료 · 그림 포함", state: "visual",
    detail: "본문과 표는 추출되었습니다. 그림·도형 등은 별도 시각자료이며, 지원되는 그림은 이미지 인식 모델에서 참고합니다.",
  };
  return {label: statusLabels[doc.status] ?? doc.status, state: doc.status, detail: attachmentNotice(doc) || (warnings.length?"일부 내용은 원본 파일에서 확인하세요.":"")};
}

type Preferences={order:string;kind:string;status:string;latest:boolean};
export type LibraryFilters={picker?:Preferences;view?:Preferences;query:string;latest:boolean;space?:WorkspaceSelection};
type WorkspaceDraft=import("./onedit").DeskItem & {chat:string;workspace:string|null};
type BinItem={space:string;originalPath?:string[];id:string;name:string;folder?:Space;count:number;expires:number};
type AlertItem={id:string;team:string;doc:string;name:string;source:string;actor:string;number:number;created:number;kind:string;unread:boolean};
type Summary={reviews:{team:string;doc:string;source:string;name:string;notes:number;reviewing:boolean}[];documents:Doc[];pins:string[];manual:string[];chats:{id:string;title:string;updated:number}[];
  decisions:{id:string;source:string;body:string;updated:number}[]};
type Props = {
  currentChat?:string;
  sharingChanged:()=>void;
  createDocument?:(space:string)=>void;
  ask:(space:string,task?:NoteTask)=>void;
  origin:(id:string)=>void;
  goChat:(id:string)=>void;
  archiveFile?:(d:Doc)=>void;
  togglePin?:(d:Doc)=>void;
  featured?:string[];
  inFolder?:boolean;
  historyFiles?:RecentDocument[];
  visitFile:(doc:RecentDocument)=>void;
  resumeDraft?:(item:WorkspaceDraft)=>void;
  teams?:TeamClient;
  team:boolean|Doc;
  switchLibrary:(view:boolean|Doc,link?:TeamLink)=>void;
  docked?:boolean;
  onSpace?:(space:string)=>void;
  resumePlan?:(space:string)=>void;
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
  attach: (...ids:string[]) => void;
  batch?:{items:Doc[];toggle:(d:Doc)=>void};
  open?: (doc: Doc) => void;
  download: (doc: Doc) => void;
  permit: (id: string, enabled: boolean) => void;
  remove: (id: string) => Promise<void>;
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

const scrollPositions=new WeakMap<object,Map<string,number>>();
export function FileLibrary(p: Props) {
  const {team}=p;
  const [alerts,showAlerts]=useState(false);
  const [onlyUnread,toggleUnread]=useState(false);
  const [reloadAlerts,refreshAlerts]=useState(0);
  const [alertsFailed,failAlerts]=useState(false);
  const [binSearch,findTrash]=useState("");
  const [binOrder,orderBin]=useState("expires");
  const [emptying,confirmEmpty]=useState<BinItem[]>();
  const [binRetry,reloadBin]=useState(0);
  const [recentSearch,findRecent]=useState("");
  const [recentFilter,filterRecent]=useState("all");
  const [recentByName,sortRecent]=useState(false);
  const [quickFile,chooseQuick]=useState<{anchor:HTMLButtonElement;label:string;open:()=>void;download?:()=>void;downloadOnly:boolean}>();
  const [draftKind,filterDrafts]=useState("all");
  const [marked,markDrafts]=useState<Set<string>>(new Set());
  const [discarding,confirmDiscard]=useState<WorkspaceDraft[]>([]);
  const [sortDrafts,orderDrafts]=useState(false);
  const [events,setEvents]=useState<AlertItem[]>([]);
  const [alertOrder,orderAlerts]=useState("latest");
  const [alertsReady,readyAlerts]=useState(false);
  useEffect(()=>{
    if(!p.teams||p.picking||team)return;
    let active=true;
    let expired=false,checking=false;
    const client={...p.teams,onExpired:()=>{expired=true;p.teams?.onExpired?.();}};
    const check=()=>{
      if(document.hidden||expired||checking)return;
      checking=true;
      void request(client,"/notifications").then(items=>{
        if(active){failAlerts(false);setEvents(items);}
      }).catch(()=>{if(active){failAlerts(true);setEvents([]);}}).finally(()=>{if(active)readyAlerts(true);checking=false;});
    };
    check();
    const timer=window.setInterval(check,60000);
    window.addEventListener("focus",check);
    return ()=>{active=false;clearInterval(timer);window.removeEventListener("focus",check);};
  },[p.teams,p.picking,!!team,alerts,reloadAlerts]);
  const unread=events.filter(e=>e.unread).length+p.invitations.count;
  const [bin,showBin]=useState(false);
  const [restoredLocation,showLocation]=useState<string>();
  const [binItems,listBin]=useState<BinItem[]>();
  const [binDays,setBinDays]=useState<number>();
  const prefs=p.picking?p.filters.current.picker:p.filters.current.view;
  const [basket,pick]=useState<Doc[]>([]);
  const live=useRef(false);
  useLayoutEffect(()=>{live.current=true;return ()=>{live.current=false;};},[]);
  const toggle=(d:Doc)=>pick(old=>old.some(item=>item.id===d.id)?old.filter(item=>item.id!==d.id):[...old,d]);
  function addBatch(){
    void perform(async()=>{
      const docs=await p.read("/account/library/lookup","POST",{ids:basket.map(d=>d.id)}) as Doc[];
      if(!live.current)return;
      const valid=basket.every(item=>docs.some(d=>d.id===item.id && d.version===item.version &&
        fileAccess(p,d).canAttach));
      if(!valid)throw Error("접근 권한이나 버전이 바뀐 파일이 있습니다. 선택을 다시 확인하세요.");
      p.remember(docs);
      p.attach(...basket.map(d=>d.id));
    });
  }
  const [order,sort]=useState(prefs?.order??"latest");
  const [kind,filter]=useState(prefs?.kind??"all");
  const [status,filterStatus]=useState(prefs?.status??"all");
  const filtered=kind!=="all"||status!=="all";
  function clearFilters(){filter("all");filterStatus("all");}
  useEffect(()=>{
    if(!bin){confirmEmpty(undefined);return;}
    let active=true;
    listBin(undefined);
    p.read("/workspace-bin?policy=true","GET",undefined).then(rows=>{
      if(!active)return;
      if(Array.isArray(rows)){setBinDays(undefined);listBin(rows);return;}
      const {days,items}=rows as {days:number;items:BinItem[]};
      setBinDays(days);listBin(items);
    })
      .catch(()=>{if(active)setError("휴지통을 불러오지 못했습니다.");});
    return ()=>{active=false;};
  },[bin,p.revision,p.read,binRetry]);
  const displayedBin=binItems?.filter(item=>item.name.toLowerCase().includes(binSearch.trim().toLowerCase()))
    .sort((a,b)=>binOrder==="name"?a.name.localeCompare(b.name,"ko"):binOrder==="recent"?b.expires-a.expires:a.expires-b.expires);
  async function emptyBin(){
    if(!emptying?.length)return;
    try{
      const {removed}=await p.read("/workspace-bin/empty","POST",{items:emptying.map(item=>item.id)}) as {removed:number};
      showLocation(undefined);
      setNotice("휴지통에서 "+removed+"개를 비웠습니다.");
      findTrash("");
    }finally{confirmEmpty(undefined);reloadBin(n=>n+1);}
  }
  const [draftBox,setDraftBox]=useState(false);
  const [draftQuery,setDraftQuery]=useState("");
  const [recent,setRecent]=useState(false);
  const [pins,setPins]=useState<{id:string;title:string}[]>([]);
  const [pinRevision,bump]=useState(0);
  const [view,resetView]=useState(0);
  useEffect(()=>{
    if(!p.teams)return;
    let active=true;
    let seq=0;
    const load=()=>{
      const id=++seq;
      void request(p.teams!,"/shortcuts").then(rows=>{if(active&&id===seq)setPins(rows);})
        .catch(()=>{if(active&&id===seq)setPins([]);});
    };
    const changed=(ev:StorageEvent)=>{if(ev.key==="galpi-access-change")load();};
    const poll=setInterval(()=>{if(!document.hidden&&pins.length)load();},30000);
    window.addEventListener("storage",changed);
    window.addEventListener("galpi-access-change",load);
    void load();
    window.addEventListener("focus",load);
    return ()=>{active=false;clearInterval(poll);window.removeEventListener("storage",changed);window.removeEventListener("galpi-access-change",load);window.removeEventListener("focus",load);};
  },[p.teams,pinRevision,!!team,!!pins.length]);
  const [foldersOpen,showFolders]=useState(false);
  const searchField=useRef<HTMLInputElement>(null);
  const [origin,setOrigin]=useState<{source:string;offset:number}>();
  function clearSearch(){
    setOrigin(undefined);setQuery("");showSearch(true);searchField.current?.focus();
  }
  function personal(name:WorkspaceSelection,mode:"scope"|"recent"|"open"="scope"){
    setOrigin(undefined);if(team)p.switchLibrary(false);
    showFolders(false);expandOverview("");showSearch(false);showFilters(false);showAlerts(false);showBin(false);
    if(mode!=="scope"){clearFilters();sort("latest");setQuery("");}
    setError("");setNotice("");setDraftBox(false);setRecent(mode==="recent");setSelectedSpace(name);setEditing(undefined);
  }
  function inbox(id?:string){
    setOrigin(undefined);
    showFolders(false);showAlerts(false);showBin(false);resetView(n=>n+1);setEditing(undefined);
    p.switchLibrary(true,id?{team:id,doc:"",source:""}:undefined);
  }
  const { paged, spaces } = p;
  const [query, setQuery] = useState(p.picking?"":p.filters.current.query);
  const [latest, setLatest] = useState(prefs?.latest??(p.picking?false:p.filters.current.latest));
  const [hintDocs,setHintDocs]=useState<Doc[]>([]);
  const [selectedSpace, setSelectedSpace] = useState<WorkspaceSelection>(p.picking?(p.conversationScope||undefined):p.filters.current.space);
  useEffect(()=>{
    const state={latest,kind,status,order};
    if(p.picking)p.filters.current.picker=state;
    else p.filters.current={...p.filters.current,query,latest,space:selectedSpace,view:state};
  },[query,latest,selectedSpace,p.filters,p.picking,kind,status,order]);
  const [editing,setEditing] = useState<"create"|"rename">();
  const [parent,setParent]=useState<Space>();
  const [collapsed,fold]=useState(new Set<string>());
  const [inviting,setInviting]=useState<{name:string;source?:string;workspace?:string}>();
  const [inviteRole,setInviteRole]=useState("edit");
  const [byLink,chooseLink]=useState(false);
  const [issuing,setIssuing]=useState(false);
  function openInvitation(target:NonNullable<typeof inviting>){
    setError("");chooseLink(false);setInviteRole("edit");setInviting(target);
  }
  const [title,setTitle] = useState("");
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const feedback=useVersionFeedback();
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
  const [overview,expandOverview]=useState("");
  const [searchAll,showSearch]=useState(false);
  const [filtersOpen,showFilters]=useState(false);
  const [summary,showSummary]=useState<Summary>();
  const home=active&&!p.picking&&!recent&&!team&&!alerts&&!bin&&paged?active.name:"";
  useLayoutEffect(()=>{p.onSpace?.(home);},[home,p.onSpace]);
  useEffect(()=>{
    showSummary(undefined);
    if(!home)return;
    let current=true;
    p.read("/workspace-hub?workspace="+encodeURIComponent(home),"GET",undefined).then(data=>{
      if(current)showSummary(data as Summary);
    }).catch(()=>{if(current)setError("업무 개요를 불러오지 못했습니다.");});
    return ()=>{current=false;};
  },[home,p.revision,p.read]);
  const linkItem=(source?:string,chat?:string,enabled=true)=>void perform(async()=>{
    await p.manage("/workspace-hub","PUT",{workspace:home,chat,source,enabled});
  });
  const term=query.trim();
  const page=useLibraryPages(p.read,paged,scope,term,latest,p.revision,true,order,kind,status);
  const docs=paged?page.docs:p.docs;
  const scoped = scope===undefined ? docs : docs.filter(doc=>fileWorkspace(doc)===scope);
  function total(space?:WorkspaceSelection){
    return paged?page.total(space):histories(space===undefined?docs:docs.filter(d=>fileWorkspace(d)===space)).size;
  }
  const uploadScope=scope ?? "";
  const [drafts,setDrafts]=useState<WorkspaceDraft[]>([]);
  const recovery=!!p.resumeDraft&&!team&&!p.picking;
  const [draftStatus,setDraftStatus]=useState<"loading"|"ready"|"failed">("loading");
  const [draftRetry,retryDrafts]=useState(0);
  const needle=(draftBox?draftQuery:term).trim().normalize("NFC").toLowerCase();
  const folderDrafts=drafts.filter(item=>
    (!draftBox||draftKind==="all"||(draftKind==="new"?!item.edition:!!item.edition))&&(draftBox||scope===undefined||item.workspace===scope) &&
    (!needle||[item.name,item.originalName].some(name=>name?.normalize("NFC").toLowerCase().includes(needle))));
  const showDrafts=recovery&&!filtered&&folderDrafts.length>0;
  function openDraftBox(){
    personal(undefined);
    setDraftQuery(term);
    setDraftBox(true);
  }
  const selectedDrafts=folderDrafts.filter(d=>d.version&&marked.has(d.version));
  useEffect(()=>{markDrafts(new Set());confirmDiscard([]);},[draftBox,draftQuery,draftKind,team]);
  async function discardSelected(){
    try{
      await p.read("/onedit/workspace-drafts-discard","POST",{items:discarding.map(({slot,version})=>({slot,version}))});
      setNotice("선택한 임시본 "+discarding.length+"개를 삭제했습니다.");
    }catch{
      throw Error("삭제 결과를 확인할 수 없습니다. 최신 임시본 목록을 다시 확인해 주세요.");
    }finally{
      confirmDiscard([]);markDrafts(new Set());retryDrafts(n=>n+1);
    }
  }
  const draftRow=(d:WorkspaceDraft)=><div key={d.slot} className={draftBox?"draft-choice":undefined}>
    {draftBox&&d.version&&<input type="checkbox" aria-label={(d.originalName??d.name)+" 임시본 선택"}
      checked={marked.has(d.version)} disabled={blocked||(!marked.has(d.version)&&marked.size>=100)}
      onChange={e=>{const next=new Set(marked);if(e.target.checked)next.add(d.version!);else next.delete(d.version!);markDrafts(next);}}/>}
    <button className="doc-line" disabled={blocked} onClick={()=>p.resumeDraft?.(d)}>
      <Icon name="editor"/><span title={d.originalName??d.name}><span className="draft-title">{d.originalName??d.name}</span><small>임시본 · {d.originalName?"개인 복구 · ":""}{d.edition?"v"+d.edition+" 기준":"첫 저장 전"} · {localTime(d.touched)} · {workspaceTitle(spaces,d.workspace)}</small></span>
    </button>
    {draftBox&&d.version&&<button className="icon-btn" title="임시본 삭제" aria-label={(d.originalName??d.name)+" "+localTime(d.touched)+" 임시본 삭제"}
      disabled={blocked||draftStatus!=="ready"} onClick={()=>confirmDiscard([d])}><Icon name="trash" size={16}/></button>}
    {d.originalName&&<RecoveryDetails slot={d.slot}/>}
  </div>;
  useEffect(()=>{
    if(!recovery){setDrafts([]);return;}
    let active=true;
    setDraftStatus("loading");
    p.read("/onedit/workspace-drafts","POST",{}).then(rows=>{
      if(active){setDrafts(rows as WorkspaceDraft[]);setDraftStatus("ready");}
    }).catch(()=>{if(active){setDrafts([]);setDraftStatus("failed");}});
    return ()=>{active=false;};
  },[recovery,p.read,p.revision,draftRetry]);
  const blocked=p.blocked || busy;
  const canMove=!p.picking && !!spaces && !blocked && !p.editorOpen;
  const canUpload=!blocked && !p.web;

  async function perform(action:()=>Promise<void>) {
    if (operation.current || p.blocked) return;
    operation.current=true;
    feedback.clear();
    setBusy(true);
    setError("");
    setNotice("");
    try { await action(); }
    catch(err) { setError(err instanceof Error ? err.message : String(err)); }
    finally {operation.current=false;setBusy(false);}
  }
  function editWorkspace(kind:"create"|"rename", space?:Space) {
    setOrigin(undefined);if(team)p.switchLibrary(false);
    showAlerts(false);showBin(false);showFilters(false);clearFilters();setDraftBox(false);setRecent(false);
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
      personal(value.name,"open");
    });
  }
  function deleteWorkspace(space:Space) {
    if(spaces?.some(s=>s.parent===space.name)){setError("하위 업무공간이 남아 있어 삭제할 수 없습니다.");return;}
    if(!confirm(p.paged?`‘${space.title||space.name}’과 메모, 내부 파일을 휴지통으로 옮길까요? 공유 중이거나 대화·기억이 연결된 공간은 보호됩니다.`:"업무공간을 삭제할까요?")) return;
    void perform(async()=>{
      await p.manage(p.paged?"/workspace-bin":"/workspaces",p.paged?"POST":"DELETE",{workspace:space.name});
      if(selectedSpace===space.name){setSelectedSpace(undefined);setEditing(undefined);}
    });
  }
  type Move = {doc:Doc;to:string;grouped:boolean;shared:boolean};
  const [pendingMove,confirmMove]=useState<Move>();
  function moveFile(doc:Doc,to:string) {
    if(!canMove || fileWorkspace(doc)===to) return;
    if(doc.sharedTeam){setError("공유 관리에서 공유를 종료한 후 이동하세요.");return;}
    const grouped=(doc.editions??0)>1 || !!doc.newest && docs.some(d=>d.newest===doc.newest && d.id!==doc.id);
    if(grouped&&!doc.historyToken){setError("버전 목록을 다시 불러온 뒤 이동하세요.");page.reload();return;}
    const shared=!!spaces?.some(s=>s.name===to&&s.shared);
    const next={doc,to,grouped,shared};
    // A blocking browser dialog inside a select change can suspend the entire
    // workspace before a request is sent. Only lock after explicit approval.
    if(grouped||shared)confirmMove(next);
    else commitMove(next);
  }
  function commitMove({doc,to,shared,grouped}:Move){
    confirmMove(undefined);
    if(!canMove)return;
    const destination=spaces?.find(s=>s.name===to);
    if(to&&(!destination||!!destination.shared!==shared)){
      setError("대상 업무공간이 변경되었습니다. 다시 선택하세요.");return;
    }
    const target=workspaceTitle(spaces,to);
    const subject=doc.name+(grouped?" · 모든 버전":"");
    void perform(async()=>{
      setNotice(subject+" → "+target+" 이동 중…");
      try{
        await p.manage("/files/"+doc.id+"/workspace","PUT",{workspace:to,previous:fileWorkspace(doc),
          historyToken:fileWorkspace(doc)===null?undefined:doc.historyToken});
        setNotice(subject+" · "+target+" 이동 완료");
      }catch(err){
        setNotice("");
        page.reload();
        throw err;
      }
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
        if(added&&!base&&(term||filtered||order!=="latest")){
          setQuery("");clearFilters();sort("latest");showFilters(false);
        }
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
      if(["confirm","unconfirm","restore"].includes(action)){
        feedback.done(doc.version,action);
        return;
      }
      setNotice(({split:"별도 문서로 분리했습니다.",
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
  const allRows=Array.from(histories(scoped).values());
  const visible=recent?allRows.slice(0,20):allRows;
  const matchesRecent=(name:string)=>name.toLowerCase().includes(recentSearch.trim().toLowerCase());
  const recentMatch=(name:string,shared:boolean)=>matchesRecent(name)&&
    (recentFilter==="all"||(recentFilter==="shared"?shared:!shared));
  const recentWork=p.historyFiles?.filter(d=>d.recent!==false&&recentMatch(d.name,!!d.team))??[];
  const registered=recent?visible.map(group=>group[0]).filter(d=>recentMatch(d.name,!!d.sharedTeam)&&!recentWork.some(r=>
    r.source===d.id || (r.team&&r.team===d.sharedTeam&&r.doc===d.sharedDoc))):[];
  if(recentByName){
    recentWork.sort((a,b)=>a.name.localeCompare(b.name,"ko"));
    registered.sort((a,b)=>a.name.localeCompare(b.name,"ko"));
  }
  const recentActions=(label:string,open:()=>void,download?:(()=>void),downloadOnly=false)=>
    <button className="icon-btn" aria-label={label+" 빠른 작업"} disabled={blocked} aria-haspopup="menu"
      onClick={e=>chooseQuick({anchor:e.currentTarget,label,open,download,downloadOnly})}><Icon name="dots"/></button>;
  const searchBoth=p.teams&&paged&&term&&scope===undefined;
  const caption=term?(searchBoth?"내 파일 ":"")+(latest?"최신 버전 검색 결과":"검색 결과"):filtered?"필터 결과":"문서";
  const pageError=failed&&<p role="alert">{page.more?"다음 파일을":term?"검색 결과를":"파일 목록을"} 불러오지 못했습니다. <button className="secondary" onClick={page.next}>다시 시도</button></p>;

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
  const creatingChild=!!(parent&&editing);
  const treeVisible=foldersOpen||creatingChild||!!editing;
  function nameForm(depth:number) {
    return editing && <form className="workspace-name-form" onKeyDown={e=>{
      if(e.key==="Escape"&&!e.nativeEvent.isComposing){e.stopPropagation();if(!blocked)setEditing(undefined);}
    }} style={parent?{marginLeft:Math.min(depth,6)*15}:undefined} onSubmit={e=>{e.preventDefault();persistWorkspace();}}>
        {parent&&<small>공유 권한은 별도로 설정합니다.</small>}
        <label>업무공간 이름<input aria-label="업무공간 이름" autoFocus required placeholder="예) 1월 업무계획" maxLength={200} value={title} onChange={e=>setTitle(e.target.value)} disabled={blocked}/></label>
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
  function folder(name:WorkspaceSelection,label:string,count:number|undefined,space?:Space,depth=0) {
    const key=name===undefined?"all":name===null?"original":"space:"+name;
    const icon=name===undefined?"file":space?.shared?"people":"folder";
    const button=<button key={key} type="button" className={"workspace-folder"+(!draftBox&&!alerts&&!bin&&!team&&!recent&&scope===name?" selected":"")}
      data-icon={icon}
      aria-pressed={!draftBox&&!alerts&&!bin&&!team&&!recent&&scope===name} data-workspace={typeof name==="string"?name:undefined}
      data-drag-over={dropTarget===key?"true":undefined} onClick={()=>{personal(name);}}
      onDragOver={e=>dragOver(e,name,key)} onDragLeave={()=>setDropTarget(undefined)} onDrop={e=>drop(e,name)}>
      <Icon name={icon} size={17}/><span title={label}>{label}</span>
      <small title={count===undefined?(failed?"파일 수 확인 실패":"파일 수 확인 중"):undefined}>{count??"—"}</small>
    </button>;
    if(!space)return button;
    function position(e:DragEvent){
      const r=e.currentTarget.getBoundingClientRect();
      const horizontal=getComputedStyle(e.currentTarget.parentElement!).flexDirection==="row";
      return horizontal?e.clientX>=r.left+r.width/2:e.clientY>=r.top+r.height/2;
    }
    return <div key={key} className="space-row" style={{paddingLeft:Math.min(depth,6)*15}} draggable={!blocked&&!p.picking}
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
      {!p.picking&&<button className="icon-btn space-more" aria-label={label+" 옵션"} aria-expanded={menu?.space.name===space.name}
        disabled={blocked} onClick={e=>setMenu(menu?.space.name===space.name?undefined:{space,anchor:e.currentTarget})}>
        <Icon name="dots" size={16}/></button>}
    </div>;
  }
  const empty=!showDrafts&&!loading&&!failed&&!term&&!filtered&&!scoped.length&&!(scope===undefined&&searchAll);
  const mainDocs=summary?.documents??[];
  const documentsTitle=mainDocs.some(d=>d.final||summary?.pins.includes(d.series??d.id))?"주요 문서":"최근 문서";
  const library=useRef<HTMLElement>(null);
  useLayoutEffect(()=>{
    const el=library.current,body=el?.closest(".panel-body");
    if(!body||!el||p.picking)return;
    const positions=scrollPositions.get(p.filters)??new Map<string,number>();
    scrollPositions.set(p.filters,positions);
    const key=JSON.stringify([scope,team,alerts,bin,recent,draftBox,draftQuery,term,kind,status,order]);
    const y=positions.get(key)??0;
    let restoring=true;
    function restore(){
      if(!body||!restoring)return;
      body.scrollTop=y;
      if(Math.abs(body.scrollTop-y)<1)restoring=false;
    }
    // Closing a dialog hides its layout before child cleanup can read scrollTop.
    let last=y;
    function remember(){
      if(!restoring&&body?.clientHeight)last=body.scrollTop;
    }
    body.addEventListener("scroll",remember);
    const stop=()=>{restoring=false;};
    const observer=new ResizeObserver(restore);
    observer.observe(el);
    restore();
    body.addEventListener("wheel",stop);
    body.addEventListener("pointerdown",stop);
    return ()=>{
      remember();
      body.removeEventListener("scroll",remember);
      positions.delete(key);
      if(last)positions.set(key,last);
      if(positions.size>60)positions.delete(positions.keys().next().value!);
      observer.disconnect();
      body.removeEventListener("wheel",stop);
      body.removeEventListener("pointerdown",stop);
    };
  },[p.filters,p.picking,scope,team,alerts,bin,recent,draftBox,draftQuery,term,kind,status,order]);
  const canLink=!!home&&!!p.currentChat&&summary&&!summary.chats.some(c=>c.id===p.currentChat);
  const siblings=children.get(menu?.space.parent??"")??[];
  const menuIndex=siblings.findIndex(s=>s.name===menu?.space.name);
  return <section id="library" ref={library} className={(spaces||p.teams)?"workspace-library":undefined}>
    {(spaces||p.teams) && <nav className="workspace-rail" aria-label="업무공간 관리">
      <div className="workspace-views" role="group" aria-label="파일 보기">
        {folder(undefined,"모든 파일",total())}
        {folder("","미분류",total(""))}
        <button className={"workspace-folder"+(recent&&!team?" selected":"")} onClick={()=>personal(undefined,"recent")}><Icon name="clock" size={17}/><span>최근 파일</span></button>
        {p.resumeDraft&&!p.picking&&<button className={"workspace-folder"+(draftBox&&!team?" selected":"")} aria-pressed={draftBox&&!team}
          aria-label="임시 문서함" onClick={()=>{if(!draftBox||team)openDraftBox();}}><Icon name="editor" size={17}/><span>임시 문서함</span><small>{recovery&&draftStatus==="ready"?drafts.length:""}</small></button>}
        {p.teams&&<button aria-label="공유 문서함" className={"workspace-folder"+(team?" selected":"")} onClick={()=>inbox()}>
          <Icon name="people" size={17}/><span>공유 문서함</span>{!!p.invitations.count&&<small>초대 {p.invitations.count}</small>}</button>}
        {p.teams&&!p.picking&&<button aria-label="알림함" className={"workspace-folder"+(alerts&&!team?" selected":"")} onClick={()=>{personal(undefined,"open");showAlerts(true);}}>
          <Icon name="mail" size={17}/><span>알림함</span>{unread>0&&<small>{unread}</small>}</button>}
        {paged&&!p.picking&&<button className={"workspace-folder"+(bin&&!team?" selected":"")} onClick={()=>{personal(undefined,"open");showBin(true);}}><Icon name="trash" size={17}/><span>휴지통</span></button>}
        {!!total(null) && folder(null,"원래 대화만",total(null))}
      </div>
      {spaces&&(!p.picking||spaces.length>0)&&<><div className="workspace-rail-head">{!p.docked&&<b className={spaces.length?"has-folders":undefined}>내 업무공간</b>}
        {spaces.length>0&&<button className="folder-switch" aria-expanded={treeVisible}
          onClick={()=>showFolders(!foldersOpen)} disabled={creatingChild}>{p.docked?"공간 목록":"내 업무공간"} <Icon name={treeVisible?"up":"down"} size={15}/></button>}
        {!p.picking&&<button className="icon-btn" aria-label="새 업무공간" title="새 업무공간" disabled={blocked} onClick={()=>editWorkspace("create")}><Icon name="plus"/>{!spaces.length&&!editing&&<span>만들기</span>}</button>}</div>
      {!parent && nameForm(0)}
      <div className="workspace-folders" data-expanded={treeVisible}>{(!p.docked||treeVisible)&&tree()}</div>
      {menu&&menuIndex>=0&&<Popover anchor={menu.anchor} label="업무공간 옵션" close={()=>setMenu(undefined)}>
        <button onClick={()=>editWorkspace("create",menu.space)}><Icon name="plus" size={16}/>하위 업무공간 만들기</button>
        <button onClick={()=>editWorkspace("rename",menu.space)}><Icon name="pen" size={16}/>이름 변경</button>
        {!p.picking&&<button disabled={blocked} onClick={()=>{
          const space=menu.space;
          void perform(async()=>{
            await p.manage("/workspaces/discovery","PUT",{workspace:space.name,enabled:!space.discoverable});
            setNotice(space.discoverable?"일반 대화에서 자동 참조를 껐습니다.":"일반 대화에서도 이 공간의 자료를 참조합니다.");
          });
        }}><Icon name="search" size={16}/>{menu.space.discoverable?"일반 대화에서 자동 참조 끄기":"일반 대화에서도 자동 참조"}</button>}
        {siblings.length>1&&<>
          <button disabled={menuIndex===0} onClick={()=>reorder(menu.space.name,siblings[menuIndex-1].name,false)}><Icon name="up"/>위로 이동</button>
          <button disabled={menuIndex===siblings.length-1} onClick={()=>reorder(menu.space.name,siblings[menuIndex+1].name,true)}><Icon name="down"/>아래로 이동</button>
        </>}
        <button className="danger" onClick={()=>deleteWorkspace(menu.space)}><Icon name="trash" size={16}/>삭제</button>
      </Popover>}
      {pins.map(pin=><button className="workspace-folder" key={pin.id} onClick={()=>inbox(pin.id)}><Icon name="people" size={17}/><span>{pin.title}</span><small>바로가기</small></button>)}

    </>}</nav>}
    {team&&p.teams?<Teams backToSearch={origin?()=>p.switchLibrary(false):undefined} key={JSON.stringify([view,p.link?.team,p.link?.doc,p.link?.source])} pins={pins} changed={()=>bump(n=>n+1)} client={p.teams} invitations={p.invitations} link={p.link} publish={team===true?undefined:team}/>:
    draftBox&&recovery?<div className="workspace-files">
      <div className="file-toolbar">
        <h3>임시 문서함</h3>
        <div className="file-finder"><Icon name="search" size={18}/>
          <input type="search" aria-label="임시본 파일명 검색" placeholder="임시본 파일명 검색" autoFocus maxLength={256}
            value={draftQuery} onChange={e=>setDraftQuery(e.currentTarget.value)}
            onKeyDown={e=>{if(e.key==="Escape"&&draftQuery){e.stopPropagation();e.preventDefault();setDraftQuery("");}}}/>
        </div>
        <small role="status">{draftStatus==="ready"?"임시본 "+folderDrafts.length+"개":draftStatus==="loading"?"임시본 확인 중…":""}</small>
      </div>
      <div className="workspace-drafts">
        <p>임시본은 파일명으로만 검색됩니다. 연결된 대화나 원본을 영구 삭제하면 함께 삭제됩니다.</p>
        {draftStatus==="failed"&&<button className="secondary" onClick={()=>retryDrafts(n=>n+1)}>임시본 다시 불러오기</button>}
        {draftStatus==="ready"&&!folderDrafts.length&&<p>{needle?"일치하는 임시본이 없습니다.":"임시본이 없습니다."}</p>}
        <div className="draft-tools">
        <select aria-label="임시본 구분" value={draftKind} onChange={e=>filterDrafts(e.target.value)}>
          <option value="all">전체</option><option value="new">첫 저장 전</option><option value="saved">저장본 기반</option>
        </select>
        <button disabled={blocked||!folderDrafts.some(d=>d.version)||draftStatus!=="ready"}
          onClick={()=>markDrafts(marked.size?new Set():new Set(folderDrafts.flatMap(d=>d.version?[d.version]:[]).slice(0,100)))}>
          {marked.size?"선택 해제":folderDrafts.length>100?"앞 100개 선택":"전체 선택"}</button>
        <button disabled={blocked||!selectedDrafts.length||draftStatus!=="ready"} onClick={()=>confirmDiscard(selectedDrafts)}>선택 삭제 ({selectedDrafts.length})</button>
        <button onClick={()=>orderDrafts(old=>!old)}>{sortDrafts?"최근순으로 보기":"파일명순으로 보기"}</button>
        </div>
        {discarding.length>0&&<Modal title="임시본 삭제" close={()=>{if(!blocked)confirmDiscard([])}}>
          <div className="panel-body">
            <p>임시본 {discarding.length}개를 영구 삭제합니다. 저장한 버전과 대화는 유지됩니다. 열려 있는 문서는 먼저 저장하세요.</p>
            <ul>{discarding.map(d=><li key={d.slot}>{d.originalName??d.name} · {localTime(d.touched)}</li>)}</ul>
          </div>
          <div className="draft-tools">
            <button className="secondary" disabled={blocked} onClick={()=>confirmDiscard([])}>취소</button>
            <button className="primary" disabled={blocked} onClick={()=>void perform(discardSelected)}>영구 삭제</button>
          </div>
        </Modal>}
        {(sortDrafts?[...folderDrafts].sort((a,b)=>a.name.localeCompare(b.name,"ko")):folderDrafts).map(draftRow)}
      </div>
    </div>:
    alerts&&p.teams?<div className="workspace-files">
      <h3>알림함</h3>
      <div className="alert-controls">
        <div role="group" aria-label="알림 필터">
        <button aria-pressed={!onlyUnread} onClick={()=>toggleUnread(false)}>전체</button>
        <button aria-pressed={onlyUnread} onClick={()=>toggleUnread(true)}>읽지 않음</button>
        <select aria-label="알림 정렬" value={alertOrder} onChange={e=>orderAlerts(e.target.value)}>
          <option value="latest">최신순</option><option value="oldest">오래된순</option><option value="name">파일명순</option>
        </select>
        </div>
        <div role="group" aria-label="알림 관리">
        <button onClick={()=>refreshAlerts(n=>n+1)}>새로고침</button>
        <button disabled={blocked||!events.some(e=>e.unread)} onClick={()=>void perform(async()=>{
          try{await request(p.teams!,"/notifications/read","POST",{ids:events.filter(e=>e.unread).map(e=>e.id)});}
          finally{refreshAlerts(n=>n+1);}
        })}>모두 읽음</button>
        </div>
      </div>
      {alertsFailed&&<p role="alert">알림을 불러오지 못했습니다. 새로고침해 주세요.</p>}
      {!!p.invitations.count&&<button className="hub-line" onClick={()=>inbox()}><Icon name="people"/>받은 초대 {p.invitations.count}건 확인</button>}
      {!alertsReady&&<p role="status">알림을 불러오는 중…</p>}
      {alertsReady&&!alertsFailed&&!events.some(e=>!onlyUnread||e.unread)&&!p.invitations.count&&<p>{onlyUnread?"읽지 않은 알림이 없습니다.":"알림이 없습니다."}</p>}
      {!onlyUnread&&events.some(e=>!e.unread)&&<small>읽은 알림을 포함해 최근 알림을 최대 80개까지 표시합니다.</small>}
      {events.filter(e=>!onlyUnread||e.unread)
        .sort((a,b)=>alertOrder==="name"?a.name.localeCompare(b.name,"ko"):alertOrder==="oldest"?a.created-b.created:b.created-a.created)
        .map(e=><button key={e.id} className="hub-line" onClick={()=>void perform(async()=>{
        await request(p.teams!,"/notifications/"+e.id,"PUT");
        setEvents(old=>old.map(item=>item.id===e.id?{...item,unread:false}:item));
        showAlerts(false);p.switchLibrary(true,{team:e.team,doc:e.doc,source:e.source});
      })}>
        <Icon name="file"/><span>{e.unread&&<strong className="hub-state">새 알림</strong>} {e.actor} · {e.kind}
        <small>{e.name} · v{e.number} · {localTime(e.created*1000)}</small></span><Icon name="right"/></button>)}
      {error&&<p role="alert">{error}</p>}
    </div>:
    bin?<div className="workspace-files hub-bin">
      <h3>휴지통</h3><p>{binDays&&"새로 삭제한 항목은 "+binDays+"일 동안 보관합니다. "}각 항목의 삭제 예정 시각 전까지 복구할 수 있습니다. 휴지통에 없는 버전은 유지됩니다.</p>
      {error&&<p role="alert">{error}</p>}
      {notice&&<p role="status">{notice}</p>}
      {notice&&restoredLocation!==undefined&&<button className="team-link" onClick={()=>personal(restoredLocation,"open")}>복구 위치 열기</button>}
      <div className="draft-tools">
        <input type="search" aria-label="휴지통 검색" placeholder="이름 검색" value={binSearch} onChange={e=>findTrash(e.target.value)}/>
        <select aria-label="휴지통 정렬" value={binOrder} onChange={e=>orderBin(e.target.value)}>
          <option value="expires">삭제 예정일 빠른순</option><option value="recent">삭제 예정일 늦은순</option><option value="name">이름순</option>
        </select>
        <button className="danger" disabled={blocked||!binItems?.length||!!binSearch.trim()} onClick={()=>confirmEmpty(binItems)}>휴지통 비우기</button>
      </div>
      {binSearch.trim()&&!!binItems?.length&&<small>전체를 비우려면 검색어를 지우세요.</small>}
      {!binItems&&(error?<button onClick={()=>{setError("");reloadBin(n=>n+1);}}>다시 불러오기</button>:<p role="status">휴지통을 불러오는 중…</p>)}
      {binItems?.length===0&&<p>휴지통이 비어 있습니다.</p>}
      {!!binItems?.length&&!displayedBin?.length&&<p>이름이 일치하는 항목이 없습니다.</p>}
      {emptying&&<Modal title="휴지통 비우기" close={()=>{if(!blocked)confirmEmpty(undefined);}}>
        <div className="panel-body">
          <p>아래 {emptying.length}개와 포함된 업무 메모, 파일 버전 {emptying.reduce((n,i)=>n+i.count,0)}개를 영구 삭제합니다. 복구할 수 없습니다.</p>
          <ul>{emptying.map(i=><li key={i.id}>{i.name}{i.folder?" · 업무공간":""}</li>)}</ul>
        </div>
        <div className="draft-tools">
          <button data-initial-focus className="secondary" disabled={blocked} onClick={()=>confirmEmpty(undefined)}>취소</button>
          <button className="danger" disabled={blocked} onClick={()=>void perform(emptyBin)}>모두 영구 삭제</button>
        </div>
      </Modal>}
      {displayedBin?.map(item=><div key={item.id} className="hub-line">
        <Icon name={item.folder?"folder":"file"}/><span>{item.name}
        <small>원래 위치 · {item.originalPath?.join(" › ")||workspaceTitle(spaces,item.space)}</small>
        <small>{item.folder?"버전 "+item.count+"개 · ":""}{localTime(item.expires*1000)} 삭제 예정</small></span>
        <button className="secondary" disabled={blocked} onClick={()=>void perform(async()=>{
          await p.manage("/workspace-bin/"+item.id+"/restore","POST",{});
          showLocation(item.space);setNotice(item.name+" 복구 완료");reloadBin(n=>n+1);
        })}>복구</button></div>)}
    </div>:
    recent&&p.historyFiles&&!p.picking?<div className="workspace-files">
      <h3>최근 파일</h3><div className="draft-tools">
        <input type="search" aria-label="최근 파일 검색" placeholder="목록에서 파일명 검색" value={recentSearch} onChange={e=>findRecent(e.target.value)}/>
        <select aria-label="최근 파일 구분" value={recentFilter} onChange={e=>filterRecent(e.target.value)}>
          <option value="all">전체</option><option value="personal">내 문서</option><option value="shared">공유 문서</option>
        </select>
        <button onClick={()=>sortRecent(v=>!v)}>{recentByName?"최근순으로 보기":"파일명순으로 보기"}</button>
      </div>
      {quickFile&&<Popover anchor={quickFile.anchor} label={quickFile.label+" 빠른 작업"} close={()=>chooseQuick(undefined)}>
        <button onClick={quickFile.open}>{quickFile.downloadOnly?"원본 다운로드":"문서 열기"}</button>
        {quickFile.download&&<button onClick={quickFile.download}>원본 다운로드</button>}
        <button onClick={()=>{personal(undefined);setQuery(quickFile.label);showSearch(true);}}>모든 파일에서 찾기</button>
      </Popover>}
      {!!term&&!failed&&!loading&&!scoped.length&&<div className="batch-tools">
        {latest&&<button className="secondary" onClick={()=>setLatest(false)}>이전 버전 포함</button>}
        {scope!==undefined&&<button className="secondary" onClick={()=>personal(undefined)}>모든 업무공간에서 다시 검색</button>}
      </div>}
      {pageError}
      {!recentWork.length&&!registered.length&&!loading&&!failed&&<div className="files-empty"><strong>최근 파일이 없습니다</strong>
        <button className="secondary" onClick={()=>personal(undefined)}>모든 파일로 이동</button></div>}
      {recentWork.length>0&&<h4>최근 편집</h4>}
      {recentWork.map(d=><div key={d.key} className="hub-line">
        <button className="recent-open" title={d.name} disabled={blocked} onClick={()=>p.visitFile(d)}>
          <FileIcon name={d.name}/><span>{d.name}<small>{d.team?"공동편집":"내 문서"} · {localTime(d.touched)}</small></span>
        </button>{recentActions(d.name,()=>p.visitFile(d))}</div>)}
      {registered.length>0&&<><h4>최근 등록</h4>
        {registered.map(d=>{
          const edit=p.open&&/\.hwpx?$/i.test(d.name);
          const open=()=>edit?openFile(p,d):p.download(d);
          return <div key={d.id} className="hub-line">
            <button className="recent-open" title={d.name} disabled={blocked} onClick={open}>
              <FileIcon name={d.name}/><span>{d.name}</span><small>v{d.version}</small><Icon name={edit?"editor":"download"}/></button>
            {recentActions(d.name,open,edit?()=>p.download(d):undefined,!edit)}</div>;
        })}</>}
    </div>:
    <div className="workspace-files" onDragOver={e=>{if(e.dataTransfer.types.includes("Files"))dragOver(e,scope===null?null:uploadScope,"files");}}
      onDragLeave={e=>{if(!(e.relatedTarget instanceof Node)||!e.currentTarget.contains(e.relatedTarget))setDropTarget(undefined);}}
      onDrop={e=>{if(e.dataTransfer.types.includes("Files"))drop(e,scope===null?null:uploadScope);}} data-drag-over={dropTarget==="files"?"true":undefined}>
      {home&&active?.parent&&<button className="team-link" onClick={()=>personal(active.parent)}>‹ {workspaceTitle(spaces!,active.parent)}</button>}
      {spaces && <div className="workspace-heading">
        <h3>{p.picking&&"대화에 첨부 · "}{recent?"최근 파일":scope===undefined?"모든 파일":workspaceTitle(spaces,scope)}</h3>
        {empty&&scope===undefined&&paged&&p.teams&&<button className="icon-btn" title="공유 파일 검색" aria-label="공유 파일 검색" onClick={()=>showSearch(true)}><Icon name="search"/></button>}
        {p.createDocument&&!p.picking&&scope!==null&&<button className="secondary" disabled={blocked}
          onClick={()=>p.createDocument?.(uploadScope)}><Icon name="editor" size={16}/>새 한글 문서</button>}
        {home&&p.resumePlan&&<button className="primary" disabled={blocked||loading}
          onClick={()=>p.resumePlan?.(home)}>주간계획으로 돌아가기</button>}
        {home&&<button className="secondary" disabled={blocked} onClick={()=>p.ask(home)}><Icon name="chat" size={16}/>AI 대화 시작</button>}
        {active&&p.teams&&!p.picking&&<button className="secondary" disabled={blocked} onClick={()=>active.shared?invite({workspace:active.name}):openInvitation({name:active.title||active.name,workspace:active.name})}><Icon name="people" size={16}/>{active.shared?"공유 관리":"업무공간 초대"}</button>}
      </div>}
      {!home&&p.resumePlan&&spaces&&<p className="workspace-feedback">
        주간계획에 쓸 자료는 업무공간을 선택하거나 새로 만든 뒤 올려 주세요.
      </p>}
      {feedback.toast}
      {!!error && <p className="workspace-feedback" role="alert">{error}</p>}
      {!!notice && <p className="workspace-feedback" role="status">{notice}</p>}
      {home&&p.teams&&<WorkspaceNote key={home} client={p.teams} target={{space:home}} ask={p.discover&&!blocked?task=>p.ask(home,task):undefined}/>}
      {home&&!!children.get(home)?.length&&<section className="hub-children"><h4>하위 업무공간</h4>
        <div>{children.get(home)?.map(child=>folder(child.name,child.title||child.name,total(child.name)))}</div>
      </section>}
      {active?.shared&&<p className="workspace-feedback">새로 올리는 파일도 이 업무공간 구성원에게 공유됩니다.</p>}
      {active?.discoverable&&!p.picking&&<small className="hub-discovery">일반 대화에서도 자동 참조 중</small>}
      {home&&summary&&!term&&!filtered&&<>
        {summary.reviews.length>0&&<details className="hub-feedback">
          <summary>검토 중이거나 미해결 의견이 있는 문서 {summary.reviews.length}개</summary>
          {summary.reviews.map(r=><button key={r.doc} className="hub-line" onClick={()=>p.switchLibrary(true,r)}>
            <Icon name="chat"/><span>{r.name}</span><small>{r.reviewing?"검토 중 · ":""}미해결 의견 {r.notes}개</small><Icon name="right"/></button>)}
        </details>}
        {(mainDocs.length>0||summary.chats.length>0||summary.decisions.length>0)&&<>
          <button type="button" className="hub-fold" aria-expanded={overview===home} onClick={()=>expandOverview(overview===home?"":home)}>
            업무 개요<Icon name={overview===home?"up":"down"} size={16}/>
          </button>
          <div key={home} className="hub-cards">
          {mainDocs.length>0&&<section><h4>{documentsTitle}</h4>
            {mainDocs.map(d=><button key={d.id} className="hub-line" onClick={()=>/\.hwpx?$/i.test(d.name)&&p.open?openFile(p,d):p.download(d)}>
              <Icon name="file" size={16}/><span>{d.name}</span><small>{d.final?"확정 ":""}v{d.version}</small></button>)}
          </section>}
          {summary.chats.length>0&&<section><h4>관련 대화</h4>
            {summary.chats.map(c=><div className="hub-line" key={c.id}>
              <Icon name="chat" size={16}/><button onClick={()=>p.goChat(c.id)}>{c.title}</button>
              {summary.manual.includes(c.id)&&<button className="team-link" onClick={()=>linkItem(undefined,c.id,false)}>연결 해제</button>}</div>)}
          </section>}
          {summary.decisions.length>0&&<section><h4>결정사항</h4>
            {summary.decisions.map(d=><button key={d.id} className="hub-line" onClick={()=>p.origin(d.source)}>
              <span>{d.body}<small>{new Date(d.updated*1000).toLocaleDateString("ko-KR",{timeZone:"Asia/Seoul"})} · 근거 대화 열기</small></span></button>)}
          </section>}
        </div></>}
      </>}
      {home&&!empty&&<h4 className="hub-files-title">관련 파일</h4>}
      <div className={"file-toolbar"+(empty&&scope!==null?(home?" hub-empty compact-empty":" hub-empty"):"")}>
        <div className="file-tools">
          {empty&&scope!==null&&<><Icon name="folder" size={home?18:38}/><strong>{home?"관련 파일":p.picking?"대화에 첨부할 파일을 올리세요":"파일을 올려 AI와 대화하세요"}</strong>
            <span>{home?"아직 관련 파일이 없습니다":scope===undefined||scope===""?"파일을 끌어 놓거나 선택하세요. 미분류에 저장됩니다.": "파일을 끌어 놓거나 선택하세요."}</span>
            {p.picking&&scope!==undefined&&<button type="button" className="secondary" onClick={()=>personal(undefined)}>다른 업무공간에서 찾기</button>}</>}
          {!empty && paged && <div className="file-finder"><Icon name="search" size={18}/>
            <input type="search" ref={searchField} onKeyDown={e=>{if(e.key==="Escape"&&query){e.stopPropagation();e.preventDefault();clearSearch();}}} autoFocus={searchAll} aria-label="파일명 또는 본문 검색" placeholder={recovery&&!filtered?"파일명 또는 본문 검색 · 임시본은 파일명만":"파일명 또는 본문 검색 (검토 메모 제외)"}
              maxLength={256} value={query} onChange={e=>setQuery(e.currentTarget.value)}/>
          </div>}
          <input type="file" aria-label="업무공간 파일 첨부" ref={filePicker} hidden multiple disabled={!canUpload||scope===null} onChange={e=>{
            const files=Array.from(e.currentTarget.files??[]);e.currentTarget.value="";uploadFiles(files,uploadScope);
          }}/>
          {(!empty||filtered)&&paged&&<button className="secondary hub-filter" aria-expanded={filtersOpen}
            onClick={()=>showFilters(!filtersOpen)}>필터{filtered||order!=="latest"?" 적용 중":""}<Icon name={filtersOpen?"up":"down"} size={14}/></button>}
          {(!empty||filtered)&&paged&&filtersOpen&&<div className="hub-sort">
            <select aria-label="파일 형식" value={kind} onChange={e=>filter(e.target.value)}>
              <option value="all">모든 형식</option><option value="hancom">한글 문서</option></select>
            <select aria-label="파일 상태" value={status} onChange={e=>filterStatus(e.target.value)}>
              <option value="all">모든 상태</option><option value="shared">공유 중</option><option value="archived">보관</option><option value="allowed">AI 사용 허용</option><option value="blocked">AI 사용 차단</option></select>
            <select aria-label="파일 정렬" value={order} onChange={e=>sort(e.target.value)}>
              <option value="latest">최신순</option><option value="oldest">오래된순</option></select>
          </div>}
          {scope!==null&&<button className={empty&&home?"secondary":"primary"} disabled={!canUpload} onClick={()=>filePicker.current?.click()}><Icon name="plus" size={17}/>파일 올리기</button>}
        </div>
        {p.picking&&p.paged&&<div className="batch-tools">
          <span>여러 버전 선택 · {basket.length}개</span>
          {basket.map(d=><button key={d.id} disabled={blocked} onClick={()=>toggle(d)} aria-label={d.name+" v"+d.version+" 선택 해제"}>{d.name} v{d.version} ×</button>)}
          <button className="primary" disabled={blocked||!basket.length||p.web} onClick={addBatch}>선택한 {basket.length}개 첨부</button>
        </div>}
        {(empty||filtersOpen||p.picking)&&<AttachmentFormats/>}
        {!empty&&(loading||!!total()||!!term||filtered) && <div className="file-filters">
          {!failed&&<span role="status">{loading?(term?"검색 중…":"파일 목록을 불러오는 중…"):term&&showDrafts?
            "저장본 "+visible.length+(page.more?"+":"")+"개 · 임시본 "+folderDrafts.length+"개":searchBoth&&!filtered?caption:caption+" "+(term||filtered?visible.length+(page.more?"+":""):total(scope)??"—")+"개"}</span>}
          {paged && term && <label><input type="checkbox" checked={latest} disabled={failed} onChange={e=>setLatest(e.target.checked)}/> 최신본 기준 검색</label>}
        </div>}
      </div>
      {recovery&&!filtered&&draftStatus==="loading"&&!showDrafts&&<div className="workspace-drafts draft-pending" role="status">임시본 확인 중…</div>}
      {recovery&&draftStatus==="failed"&&<button className="team-link" onClick={()=>retryDrafts(n=>n+1)}>임시본 조회 실패 · 다시 시도</button>}
      {showDrafts&&<details className="workspace-drafts" key={JSON.stringify([scope,!!term])} open={!!term}>
        <summary>{term?"임시본 · 파일명 일치":"임시본 이어서 편집"} · {folderDrafts.length}개</summary>
        <div className="draft-preview">{folderDrafts.slice(0,5).map(draftRow)}</div>
        {folderDrafts.length>5&&<button className="team-link" onClick={openDraftBox}>모든 업무공간의 임시본 보기</button>}
      </details>}
      {searchBoth&&filtered&&<small>필터를 해제하면 공유 문서함도 함께 검색합니다.</small>}
      {paged && term && latest && <small>최신본에서만 검색합니다. 이전 버전은 버전 기록에서 열거나 첨부할 수 있습니다.</small>}
      {p.teams && searchBoth && !filtered && <SharedHits listed={new Set(visible.map(group=>group[0]).filter(d=>d.sharedTeam&&d.sharedDoc).map(d=>d.id))} key={JSON.stringify([term,latest])}
        origin={origin} restored={()=>setOrigin(undefined)} drafts={showDrafts} clear={clearSearch} personal={loading||failed?undefined:visible.length+(page.more?"+":"")} client={p.teams} term={term} latest={latest} open={(target,offset)=>{setOrigin({source:target.source,offset});p.switchLibrary(true,target);}}/>}
      {!!progress.length && <p role="status">파일 등록 중 · {progress.filter(i=>i.id||i.error).length}/{progress.length}</p>}
      {failures && <div role="alert" className="workspace-feedback">
        {failures.items.map((item,i)=><p key={i}>{item.file.name} · {item.error}</p>)}
        <button className="secondary" disabled={!canUpload} onClick={()=>uploadFiles(failures.items.map(i=>i.file),failures.workspace,failures.base)}>실패한 파일 다시 시도</button>
      </div>}
      {!loading && !failed && !scoped.length && (filtered||(!term&&scope===null)) && <div className="files-empty"><Icon name="folder" size={36}/>
        {!filtered?<><strong>저장된 파일이 없습니다</strong><span>파일을 끌어 놓거나 첨부하세요.</span></>:
          <><strong>조건에 맞는 파일이 없습니다</strong><button className="secondary" onClick={clearFilters}>필터 해제</button></>}</div>}
      {pageError}
      {!!term && !showDrafts && !searchBoth && !filtered && !failed && !loading && !scoped.length && <div className="files-empty"><Icon name="search" size={32}/>
        <strong>일치하는 저장본이 없습니다. 편집 중인 변경은 저장 후 검색됩니다.</strong>
        <button className="secondary" onClick={clearSearch}>현재 공간에서 검색어 지우기</button></div>}
      {!term && hints.length>0 && <VersionHints hints={hints} docs={hintDocs.filter(d=>scope===undefined||d.workspace===scope)}
        dismiss={hint=>setHints(all=>all.filter(h=>h!==hint))} disabled={blocked} change={versions.change}/>}
      {pendingMove&&<Modal variant="file-move-confirm" title="업무공간 이동" close={()=>confirmMove(undefined)}>
        <div className="panel-body">
          <strong>{pendingMove.doc.name}</strong>
          <p>{workspaceTitle(spaces,fileWorkspace(pendingMove.doc))} → {workspaceTitle(spaces,pendingMove.to)}</p>
          <p>{pendingMove.grouped?"이 문서의 모든 버전을 함께 이동합니다.":"이 파일을 이동합니다."}</p>
          {pendingMove.shared&&<p>이 공간의 구성원에게 최신본과 이후 버전이 공유됩니다.
            현재 파일의 AI 검색은 {pendingMove.doc.approved?"허용":"제한"} 상태이며 참여자 검색은 별도 권한을 따릅니다.</p>}
          <div className="team-bar">
            <button className="secondary" data-initial-focus onClick={()=>confirmMove(undefined)}>취소</button>
            <button className="primary" disabled={!canMove} onClick={()=>commitMove(pendingMove)}>
              {pendingMove.shared?"이동하고 공유":"모든 버전 이동"}</button>
          </div>
        </div>
      </Modal>}
      {inviting&&p.teams&&<Modal variant="member-invite" title={inviting.workspace?"업무공간 초대":/\.hwpx$/i.test(inviting.name)?"공동편집 초대":"파일 공유 초대"} close={()=>{if(!blocked&&!issuing){setInviting(undefined);setError("");}}}>
        <div className="panel-body team-panel">
          <div className="invite-scope">
            <strong><Icon name={inviting.workspace?"folder":"file"} size={18}/>{inviting.name}</strong>
            {inviting.workspace?<p>업무 메모와 이 공간에 직접 올린 파일, 앞으로 추가할 파일을 공유합니다. 하위 공간과 개인 대화는 제외됩니다.</p>:
              <p>이 파일과 이후 저장본만 공유합니다. 다른 파일과 개인 대화는 제외됩니다.{!/\.hwpx$/i.test(inviting.name)&&" 실시간 공동편집은 HWPX 파일에서만 가능합니다."}</p>}
            {!inviting.workspace&&<small>공동 저장본은 AI 검색·첨부가 기본 제한됩니다. 공유 관리에서 저장본별로 모델 사용을 허용할 수 있습니다.</small>}
          </div>
          {!byLink&&<small>지정한 회원이 로그인해 수락하면 기존 공동 작업본도 볼 수 있습니다. 회원 초대는 시간 제한이 없으며 수락 전 취소할 수 있습니다.</small>}
          <div className="coauthor-source">
            <button disabled={blocked||issuing} aria-pressed={!byLink} onClick={()=>chooseLink(false)}>회원 초대</button>
            <button disabled={blocked||issuing} aria-pressed={byLink} onClick={()=>chooseLink(true)}>링크로 초대</button>
          </div>
          <form hidden={byLink} onSubmit={e=>{
            e.preventDefault();const fields=new FormData(e.currentTarget);
            void perform(async()=>{
              const invitation=invitationFields(fields);
              const target=await bindShare(p.teams!,inviting.workspace?{workspace:inviting.workspace,invitation}:{source:inviting.source!,invitation});
              setInviting(undefined);p.sharingChanged();p.switchLibrary(true,target);
            });
          }}>
            <MemberPicker client={p.teams} initial/>
            <small>로그인한 회원이 업무공간에서 수락하면 기존 공동 작업본도 볼 수 있습니다. 직접 공동편집은 HWPX만 지원합니다.</small>
            <div className="team-bar">
              <select name="role" aria-label="초대 권한" value={inviteRole} onChange={e=>setInviteRole(e.target.value)}>
                <option value="edit">편집자 · {inviting.workspace?"메모와 문서":"문서"} 수정</option>
                <option value="view">열람자 · 보기 및 다운로드</option>
              </select>
              <button className="primary" disabled={blocked}>{inviting.workspace?"업무공간에 초대":"파일에 초대"}</button>
            </div>
            {error&&<p role="alert">{error}</p>}
          </form>
          <div hidden={!byLink}>
            <LinkInvite permission={inviteRole} onPermission={setInviteRole} client={p.teams} source={inviting.source} workspace={inviting.workspace}
              working={setIssuing} created={p.sharingChanged}/>
          </div>
        </div>
      </Modal>}
      {visible.map(history=><FileHistory key={history[0].historyToken??history[0].id} doc={history[0]} hit={page.hits?.[history[0].id]} versions={versions}
        library={{...p,batch:p.picking&&paged?{items:basket,toggle}:undefined,blocked,remove:id=>perform(()=>p.remove(id)),archiveFile:paged&&!p.picking?d=>void perform(async()=>{
          if(!d.archived&&!confirm("보관해도 "+(d.sharedTeam?"기존 공유 대상의 접근 권한":"현재 접근 권한")+"과 AI 검색 "+(d.approved?"허용":"제한")+" 상태가 유지됩니다. 보관할까요?"))return;
          await p.manage("/workspace-hub/archive","PUT",{source:d.id,enabled:!d.archived});
          setNotice(d.archived?"보관 표시를 해제했습니다.":"보관으로 표시했습니다. 공유 및 AI 검색 설정은 유지됩니다.");
        }):undefined,inFolder:scope!==undefined,featured:summary?.pins,togglePin:home&&summary?d=>linkItem(d.id,undefined,!summary.pins.includes(d.series??d.id)):undefined,invite:p.teams?d=>d.sharedTeam?p.switchLibrary(true,{team:d.sharedTeam,doc:"",source:""}):openInvitation({source:d.id,name:d.name}):undefined,share:p.teams?d=>p.switchLibrary(d):undefined}} history={history} canMove={canMove} move={moveFile} dragStart={dragStart} dragEnd={clearDrag}/>)}
      {!recent && page.more && !failed && <button className="secondary" ref={page.marker} onClick={page.next}>다음 문서 보기</button>}
      {!empty&&!p.picking&&!filtersOpen&&<AttachmentFormats/>}
      {canLink&&!term&&<button className="team-link" disabled={blocked} onClick={()=>linkItem(undefined,p.currentChat)}>＋ 현재 대화 연결</button>}
      {!p.picking&&(p.currentChat||p.conversationScope||!paged)&&p.children}
    </div>}
  </section>;
}

function openFile(p:Props,d:Doc) {
  if(!p.open || p.blocked || p.web)return;
  if(d.sharedTeam&&!confirm("공유 문서의 저장본 v"+d.version+"을 개인 편집으로 엽니다. 공동 작업본의 미저장 변경은 보이지 않으며 공동편집 중에는 사본으로만 저장할 수 있습니다. 계속할까요?"))return;
  p.remember([d]);
  p.open(d);
}

function quickActions(p: Props, d: Doc) {
  return <>
    {p.open && /\.hwpx?$/i.test(d.name) &&
      <button className="icon-btn file-open" title="온편집에서 열기" aria-label={"온편집에서 열기"+" · "+d.name+" v"+d.version} disabled={p.blocked || p.web}
        onClick={()=>openFile(p,d)}><Icon name="editor"/></button>}
    {p.invite&&(!d.newest||d.newest===d.id)&&d.workspace!==null&&<button className="icon-btn file-collab" title={/\.hwpx$/i.test(d.name)?"공동편집":"파일 공유"} aria-label={(/\.hwpx$/i.test(d.name)?"공동편집":"파일 공유")+" · "+d.name}
      disabled={p.blocked} onClick={()=>p.invite?.(d)}><Icon name="people" size={17}/></button>}
    <button className="icon-btn" title="원본 다운로드" aria-label={"원본 다운로드"+" · "+d.name+" v"+d.version}
      onClick={()=>p.download(d)}><Icon name="download"/><span>원본 다운로드</span></button>
  </>;
}

type Row = {doc: Doc; versions:VersionActions; library: Props; canMove:boolean;
  move:(doc:Doc,space:string)=>void; dragStart:(event:DragEvent,doc:Doc)=>void; dragEnd:()=>void};

function FileHistory({history:initial,hit,...props}:Row & {history:Doc[];hit?:LibraryHit}){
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
      {hit&&<small className="library-hit">{hit.kind==="name"?"파일명 일치":"본문 일치"}
        {hit.match&&<> · {hit.before}<mark>{hit.match}</mark>{hit.after}</>}</small>}
      {multiple && d.id===d.newest && !expanded && !d.final && (d.confirmed || history.some(row=>row.final)) && <small>이전 버전 확정</small>}
      {multiple && <button className="version-toggle" aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}>
        버전 {count}개<Icon name={expanded?"up":"down"} size={13}/>
      </button>}
    </FileRow>
    {expanded && multiple && <div className="version-list">
      <small className="history-label">{d.id===d.newest?"이전 버전":"다른 버전"}{hit?" · 검색 결과와 별도":""}</small>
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

function fileAccess(p:Props,d:Doc){
  const restricted=!d.approved && !(p.directChat && d.pending);
  const scopeIssue=p.paged?fileScopeIssue(d,p.conversationScope,p.spaces,p.discover):"";
  const onlyModel=d.onlyModel;
  const otherModel=!!onlyModel&&onlyModel!==p.model;
  const attached=p.selected.includes(d.id);
  const canAttach=!restricted&&!scopeIssue&&!otherModel&&!p.web;
  // Unclassified documents can be attached explicitly even when automatic
  // discovery is limited to one workspace. Archiving changes neither grant.
  const search=restricted||p.web||otherModel||d.pending?"불가":
    !p.discover?"꺼짐":scopeIssue||(p.conversationScope&&!fileWorkspace(d))?"범위 밖":
    !["extracted","partial"].includes(d.status)?"본문 없음":"가능";
  const permission=restricted?"차단":d.pending?"첨부 시 허용":"허용";
  const direct=attached?"첨부됨":!canAttach?"불가":p.blocked?"잠시 대기":"가능";
  const summary="AI 사용 "+permission+" · 자동 검색 "+search+" · 직접 첨부 "+direct;
  const reason=otherModel?(p.modelName(onlyModel)||"원래 모델")+"에서만 사용할 수 있습니다.":p.web?"웹 검색 중에는 첨부할 수 없습니다.":scopeIssue;
  return {restricted,attached,canAttach,summary,reason,scopeIssue};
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
  const {attached,restricted,canAttach,summary,reason,scopeIssue}=fileAccess(p,d);
  const disabled=p.blocked || attached || !canAttach;
  const attach=()=>{if(p.batch?.items.length){p.batch.toggle(d);return;}p.remember([d]);p.attach(d.id);};
  const label = attached ? "첨부됨" : d.newest && d.newest!==d.id ? "대화에 첨부 (이전 버전 v"+d.version+")" : "대화에 첨부";
  const {label:status, detail} = fileStatus(d);
  const subtitle=p.paged||d.status!=="extracted"?status:d.pending?"첨부 시 사용":d.approved?"AI 검색가능":status;
  return <div className={"data-row file-entry"+(p.picking?" attachment-choice":"")}>
    <div className="file-line" draggable={canMove} onDragStart={e=>{dragged.current=true;dragStart(e,d);}} onDragEnd={dragEnd}>
      {p.batch&&<input type="checkbox" aria-label={d.name+" v"+d.version+" 선택"} checked={p.batch.items.some(item=>item.id===d.id)} disabled={disabled} onChange={()=>p.batch?.toggle(d)}/>}
      <FileIcon name={d.name}/>
      <div className="file-caption">
        {p.picking?<button type="button" className="file-title-open" disabled={disabled} onClick={attach}>
          <b title={d.name}>{d.name}</b>
        </button>:p.open && /\.hwpx?$/i.test(d.name) ?
          <button type="button" className="file-title-open" disabled={p.blocked||p.web}
            onPointerDown={()=>{dragged.current=false;}}
            onClick={ev=>{if(!ev.detail||!dragged.current)openFile(p,d);}}>
            <b title={d.name}>{d.name}</b>
          </button> : <b title={d.name}>{d.name}</b>}
        <div className="file-caption-meta">
          {children}
          {!p.picking&&d.sharedTeam&&<button className="team-link" onClick={()=>p.switchLibrary(true,{team:d.sharedTeam!,doc:d.sharedDoc??"",source:d.id})}>공유 문서함 열기</button>}
          {!!d.archived&&<span className="hub-state">보관</span>}
          {!d.final&&d.id===d.newest&&((!d.archived&&(d.saved||/\.hwpx?$/i.test(d.name)))||!!d.reviewing)&&<span className="hub-state">{d.reviewing?"검토 중":"작성 중"}</span>}
          {d.final && <span className="version-final">확정본</span>}
          {multiple && <small>{d.newest===d.id?"최신본":"이전 버전"} · {d.created && localTime(d.created*1000)}</small>}
          <small>{p.spaces && !p.inFolder && workspaceTitle(p.spaces,fileWorkspace(d))+" · "}v{d.version} · {subtitle}</small>
          {detail&&<details className="file-warning"><summary>⚠ 원본 확인 필요</summary><small>{detail}</small></details>}
          {p.paged&&<small>{summary}</small>}
          {reason&&<small>{reason}</small>}
          {d.collectionRoles&&<small>{collectionRole(d)}</small>}
        </div>
      </div>
      <div className={p.picking?"file-quick picking":"file-quick"}>
        {!p.picking&&quickActions(p,d)}
        {p.picking&&scopeIssue&&d.workspace&&p.spaces?.some(s=>s.name===d.workspace)&&<button className="team-link" onClick={()=>p.ask(d.workspace!)}>{p.spaces?.find(s=>s.name===d.workspace)?.name}에서 새 대화 시작</button>}
        {p.picking&&restricted&&p.directChat&&<button title={scopeIssue||undefined} disabled={p.blocked||!!scopeIssue} onClick={()=>p.permit(d.id,true)}>사용 차단 해제</button>}
        {!p.batch?.items.length&&<button className="file-attach" aria-label={label+" · "+d.name+" v"+d.version} title={reason||d.name+" · "+label}
          disabled={disabled} onClick={attach}><Icon name={attached ? "check" : "clip"} size={17}/>
          <span>{label}</span></button>}
      </div>
    </div>
    {!p.picking&&<details className="file-options" onKeyDown={event=>{
      if(event.key==="Escape" && event.currentTarget.open && (event.target as Element).closest("dialog,details")===event.currentTarget) {
        event.preventDefault();
        event.stopPropagation();
        event.currentTarget.open=false;
        event.currentTarget.querySelector("summary")?.focus();
      }
    }} onToggle={e=>{
      // React also delivers toggle from nested dialogs and details.
      if(e.target!==e.currentTarget)return;
      setInspecting(e.currentTarget.open);
      if (e.currentTarget.open) {
        selectTool(undefined);
        if(p.paged)void p.read("/files/"+d.id+"/index","GET",undefined)
          .then(value=>setIndex(value as FileIndex)).catch(()=>setIndex(undefined));
      }
    }}>
      <summary className="icon-btn" title="상세 정보 및 관리" aria-label={d.name+" v"+d.version+" 상세 정보 및 관리"}>
        <Icon name="dots"/></summary>
      {inspecting && <div className="file-inspector">
        <div className="mobile-file-tools">{quickActions(p,d)}</div>
        <div className="file-actions">
          {d.historyToken && d.workspace!==null && <button aria-label={d.name+" v"+d.version+" 버전 관리"} aria-expanded={tool==="version"} onClick={()=>toggleTool("version")}>버전 관리</button>}
          {p.spaces && !d.sharedTeam && (!d.newest || d.newest===d.id) && <button aria-expanded={tool==="move"} onClick={()=>toggleTool("move")}>이동</button>}
          {p.archiveFile&&<button disabled={p.blocked} onClick={()=>p.archiveFile?.(d)}>{d.archived?"보관 해제":"보관"}</button>}
          {p.togglePin&&d.id===d.newest&&<button disabled={p.blocked} onClick={()=>p.togglePin?.(d)}>{p.featured?.includes(d.series??d.id)?"주요 문서 해제":"주요 문서 고정"}</button>}
          {p.share&&<button disabled={p.blocked} onClick={()=>p.share?.(d)}>팀 공간에 복사</button>}
          <button aria-expanded={tool==="info"} onClick={()=>toggleTool("info")}>파일 정보</button>
          {d.sharedTeam?<small>이동·삭제하려면 공유 관리에서 먼저 공유를 종료하세요.</small>:<button aria-label={d.name+" v"+d.version+" 삭제"} className="danger" disabled={p.blocked} onClick={()=>{
            if (window.confirm(p.paged?"‘"+d.name+"’ v"+d.version+"을 휴지통으로 옮길까요? 복구 전까지 AI 검색과 원본 열기가 중단됩니다.":"이 버전만 삭제할까요? 이전 대화에서도 원본을 열 수 없게 됩니다.")) p.remove(d.id);
          }}>{multiple?"이 버전 삭제":"삭제"}</button>}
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
          {summary}
        </small>}
        <div className="data-actions">
          {p.directChat ? <button disabled={p.blocked} onClick={()=>p.permit(d.id,(!d.approved && !(p.directChat && d.pending)))}>
            {(!d.approved && !(p.directChat && d.pending)) ? "사용 차단 해제" : "대화에서 사용 차단"}
          </button> : <label><input type="checkbox" checked={!!d.approved} disabled={p.blocked}
            onChange={e=>p.permit(d.id,e.target.checked)}/>AI 사용 허용</label>}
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
    </details>}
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
