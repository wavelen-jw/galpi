import {ConfirmAction} from "./ConfirmAction";
import {CardPreview} from "./CardPreview";
import {createPortal} from "react-dom";
import {fileScopeIssue} from "./composerDraft";
import {fileTime,localTime} from "./versionLabel";
import {WorkspaceNote,type NoteTask} from "./WorkspaceNote";
import "./workHub.css";
import "./documentBox.css";
import type {RecentDocument} from "./sidebar";
import { FileIcon } from "./FileIcon";
import { RecoveryDetails } from "./DraftRecovery";
import { attachmentNotice } from "./attachmentNotice";
export { attachmentNotice };
import { memo, useImperativeHandle, useLayoutEffect, useEffect, useRef, useState, type DragEvent, type ReactNode } from "react";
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
    <summary>지원 파일 형식</summary><FormatsBody/></details>;
}
function FormatsBody(){
  return <div>
      <p><strong>문서</strong> HWP · HWPX · DOCX · PPTX · PDF</p>
      <p><strong>표와 데이터</strong> XLSX · CSV · TSV · JSON</p>
      <p><strong>텍스트</strong> TXT · MD · MARKDOWN</p>
      <p><strong>이미지</strong> PNG · JPG · JPEG · WEBP</p>
      <p>파일당 최대 64MB · ZIP은 압축 해제 후 24MB, 폴더 포함 120개까지</p>
      <p>스캔 PDF와 이미지는 자동으로 글자를 읽습니다. 표와 숫자는 원본을 확인하세요.</p>
      <details><summary>압축 파일과 글자 인식 기준 자세히</summary>
        <p>암호 파일과 ZIP 안의 ZIP은 제외합니다. 용량은 1MB를 1,048,576바이트로 계산합니다.</p>
        <p>이미지와 글자가 없거나 큰 스캔 이미지가 있는 PDF 쪽에서 한글과 영어를 인식합니다. 스캔 PDF의 남은 쪽은 차례로 처리합니다. ZIP 안에서는 PDF 쪽과 이미지를 합해 최대 20장까지 인식합니다.</p>
      </details>
    </div>;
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
type Summary={reviews:{team:string;doc:string;source:string;name:string;notes:number;reviewing:boolean}[];documents:Doc[];pins:string[];manual:string[];chats:{id:string;title:string;updated:number}[];
  decisions:{id:string;source:string;body:string;updated:number}[]};
const shortDate=new Intl.DateTimeFormat("ko-KR",{timeZone:"Asia/Seoul",month:"2-digit",day:"2-digit"});
export type SpaceDrop={
  over:(event:DragEvent,space:string)=>void;
  drop:(event:DragEvent,space:string)=>void;
};
type Props = {
  spaceDrop?:React.Ref<SpaceDrop>;
  operationError?:string;
  experience?:ReactNode; currentChat?:string;
  sharingChanged:()=>void;
  createDocument?:(space:string)=>void;
  ask:(space:string,task?:NoteTask)=>void;
  origin:(id:string)=>void;
  goChat:(id:string)=>void;
  archiveFile?:(d:Doc)=>void;
  togglePin?:(d:Doc)=>void;
  featured?:string[];
  inFolder?:boolean;
  header:HTMLDivElement|null;
  mode:"spaces"|"recent"|"space";
  navigate:(name?:string,all?:boolean)=>void;
  olderDocuments:(last:RecentDocument)=>Promise<RecentDocument[]>;
  pinRecent:(d:RecentDocument,pin:boolean)=>void;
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




const FILE_DRAG = "application/x-galpi-workspace-file";
const fileWorkspace = (doc:Doc) => doc.workspace===undefined ? "" : doc.workspace;
type WorkspaceSelection = string | null | undefined;

const scrollPositions=new WeakMap<object,Map<string,number>>();
export function FileLibrary(p: Props) {
  const {team}=p;
  const [formats,showFormats]=useState(false);
  const [layout,setLayout]=useState<"cards"|"list">("cards");
  const [context,setContext]=useState(!p.picking?p.mode:"recent");
  const [selectedSpace, setSelectedSpace] = useState<WorkspaceSelection>(p.picking?(p.conversationScope||undefined):p.mode==="space"?p.filters.current.space:undefined);
  const missingSpace=context==="space"&&!!p.spaces&&!p.spaces.some(w=>w.name===selectedSpace);
  const overviewMode=(context==="spaces"||missingSpace)&&!p.picking&&!team;
  const inSpace=context==="space"&&!missingSpace&&!p.picking&&!team;
  const [chatCounts,countChats]=useState<Record<string,number>>();
  const [countError,setCountError]=useState(false);
  const [attempt,retryCount]=useState(0);
  useEffect(()=>{
    if(!overviewMode||!p.paged)return;
    let active=true;
    countChats(undefined);setCountError(false);
    p.read("/workspace-hub/counts","GET",undefined).then(data=>{
      if(active)countChats(data as Record<string,number>);
    }).catch(()=>{if(active)setCountError(true);});
    return ()=>{active=false;};
  },[overviewMode,p.read,p.paged,p.revision,attempt]);
  const [binSearch,findTrash]=useState("");
  const [binOrder,orderBin]=useState("expires");
  const [emptying,confirmEmpty]=useState<BinItem[]>();
  const [binRetry,reloadBin]=useState(0);
  const [draftKind,filterDrafts]=useState("all");
  const [marked,markDrafts]=useState<Set<string>>(new Set());
  const [discarding,confirmDiscard]=useState<WorkspaceDraft[]>([]);
  const [sortDrafts,orderDrafts]=useState(false);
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
  const [recent,setRecent]=useState(!p.picking&&p.mode==="recent");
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
  const searchField=useRef<HTMLInputElement>(null);
  const [origin,setOrigin]=useState<{source:string;offset:number}>();
  function clearSearch(){
    setOrigin(undefined);setQuery("");showSearch(true);searchField.current?.focus();
  }
  function personal(name:WorkspaceSelection,mode:"scope"|"recent"|"open"="scope"){
    setContext("recent");setOrigin(undefined);if(team)p.switchLibrary(false);
    showSearch(false);showBin(false);
    if(mode!=="scope"){clearFilters();sort("latest");setQuery("");}
    setError("");setNotice("");setDraftBox(false);setRecent(mode==="recent");setSelectedSpace(name);setEditing(undefined);
  }
  function personalBin(){personal(undefined,"open");showBin(true);}
  function inbox(id?:string){
    setOrigin(undefined);
    showBin(false);resetView(n=>n+1);setEditing(undefined);
    p.switchLibrary(true,id?{team:id,doc:"",source:""}:undefined);
  }
  const { paged, spaces } = p;
  const [query, setQuery] = useState(p.picking||p.mode==="recent"?"":p.filters.current.query);
  const [latest, setLatest] = useState(prefs?.latest??(p.picking?false:p.filters.current.latest));
  const [hintDocs,setHintDocs]=useState<Doc[]>([]);
  useEffect(()=>{
    const state={latest,kind,status,order};
    if(p.picking)p.filters.current.picker=state;
    else p.filters.current={...p.filters.current,query,latest,space:selectedSpace,view:state};
  },[query,latest,selectedSpace,p.filters,p.picking,kind,status,order]);
  const [editing,setEditing] = useState<"create"|"rename">();
  const [parent,setParent]=useState<Space>();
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
  const drag=useRef<string|null>(null);
  const [dropTarget,setDropTarget]=useState<string>();
  const active = spaces?.find(s=>s.name===selectedSpace);
  const scope = typeof selectedSpace==="string" && selectedSpace!=="" && !active ? undefined : selectedSpace;
  const [searchAll,showSearch]=useState(false);
  const [summary,showSummary]=useState<Summary>();
  const home=inSpace&&active&&!p.picking&&!recent&&!team&&!bin&&paged?active.name:"";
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
  const page=useLibraryPages(p.read,paged&&!bin&&!team&&!draftBox,scope,term,latest,p.revision,true,order,kind,status);
  const docs=paged?page.docs:p.docs;
  const scoped = scope===undefined ? docs : docs.filter(doc=>fileWorkspace(doc)===scope);
  function total(space?:WorkspaceSelection){
    return paged?page.total(space):histories(space===undefined?docs:docs.filter(d=>fileWorkspace(d)===space)).size;
  }
  const uploadScope=scope ?? "";
  const path:Space[]=[];
  for(let next=active;next&&!path.includes(next);){
    path.unshift(next);
    const parentName:string|undefined=next.parent;
    next=spaces?.find(w=>w.name===parentName);
  }
  function discovery(space:Space){
    return <div className="discovery-toggle">
      일반 대화에서 메모와 파일 자동 참조
      <input type="checkbox" role="switch" checked={space.discoverable} disabled={blocked}
        aria-label={(space.title||space.name)+" 일반 대화에서도 자동 참조"}
        onChange={()=>void perform(async()=>{
          await p.manage("/workspaces/discovery","PUT",{workspace:space.name,enabled:!space.discoverable});
          setNotice(space.discoverable?"일반 대화에서 자동 참조를 껐습니다.":"일반 대화에서도 이 공간의 자료를 참조합니다.");
        })}/>
    </div>;
  }
  const [drafts,setDrafts]=useState<WorkspaceDraft[]>([]);
  const recovery=!!p.resumeDraft&&!p.picking;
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
      <Icon name="editor"/><span title={d.originalName??d.name}><span className="draft-title">{d.originalName??d.name}</span><small>임시본 · {d.originalName?"개인 복구 · ":""}{d.edition?"v"+d.edition+" 기준":"첫 저장 전"} · {fileTime(d.touched)} · {workspaceTitle(spaces,d.workspace)}</small></span>
    </button>
    {draftBox&&d.version&&<button className="icon-btn" title="임시본 삭제" aria-label={(d.originalName??d.name)+" "+fileTime(d.touched)+" 임시본 삭제"}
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
    showBin(false);clearFilters();setDraftBox(false);setRecent(false);
    setParent(kind==="create"?space:undefined);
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
      p.navigate(value.name);
    });
  }
  function deleteWorkspace(space:Space) {
    if(spaces?.some(s=>s.parent===space.name)){setError("하위 업무공간이 남아 있어 삭제할 수 없습니다.");return;}
    if(!confirm(p.paged?`‘${space.title||space.name}’과 메모, 내부 파일을 휴지통으로 옮길까요? 공유 중이거나 대화·기억이 연결된 공간은 보호됩니다.`:"업무공간을 삭제할까요?")) return;
    void perform(async()=>{
      await p.manage(p.paged?"/workspace-bin":"/workspaces",p.paged?"POST":"DELETE",{workspace:space.name});
      if(selectedSpace===space.name)p.navigate(undefined,true);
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
          setQuery("");clearFilters();sort("latest");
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
  const [preview,setPreview]=useState<{
    doc:Doc; others:Doc[]; versions:Pick<Doc,"name"|"version"|"created">[];
  }>();
  const versions:VersionActions={
    read:p.read,
    add:(base,file)=>uploadFiles([file],base.workspace??"",base),
    change:(doc,action,others=[])=>void perform(async()=>{
      const path="/files/"+doc.id+"/versions";
      const selection={token:doc.historyToken,others:Object.fromEntries(others.map(item=>[item.id,item.historyToken]))};
      if(action==="merge"){
        const result=await p.read(path,"POST",{...selection,action:"preview_merge"}) as {versions:Pick<Doc,"name"|"version"|"created">[]};
        if(!result.versions?.length)throw Error("묶을 문서를 다시 선택해 주세요.");
        setPreview({doc,others,versions:result.versions});
        return;
      }
      if(action==="apply_merge"){
        action="merge";
        setPreview(undefined);
      }
      await p.manage(path,"POST",{action,...selection});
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
    const files=Array.from(event.dataTransfer.files);
    const origin=drag.current;
    event.preventDefault();event.stopPropagation();clearDrag();
    if(files.length && workspace!==null) uploadFiles(files,workspace??"");
    else if(origin && typeof workspace==="string" && event.dataTransfer.getData(FILE_DRAG)===origin) {
      const doc=docs.find(d=>d.id===origin);
      if(doc) moveFile(doc,workspace);
    }
  }
  // The single navigation rail and the file list share the original move checks.
  useImperativeHandle(p.spaceDrop,()=>({
    over(event,space){
      if((event.dataTransfer.types.includes("Files")||drag.current)&&spaces?.some(w=>w.name===space))dragOver(event,space,"space:"+space);
    },
    drop(event,space){
      const target=spaces?.find(w=>w.name===space);
      if(!target||(!event.dataTransfer.files.length&&!drag.current))return;
      if(event.dataTransfer.files.length&&target.shared){
        event.preventDefault();event.stopPropagation();
        if(!confirm("‘"+(target.title||space)+"’의 구성원과 업로드한 파일을 공유할까요?")){clearDrag();return;}
      }
      drop(event,space);
    }
  }));
  const {failed,loading}=page;
  const allRows=Array.from(histories(scoped).values());
  const visible=recent&&!term?allRows.slice(0,20):allRows;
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
  function folder(name:string,label:string,count:number|undefined) {
    const key="space:"+name;
    const icon=spaces?.find(w=>w.name===name)?.shared?"people":"folder";
    return <button key={key} type="button" className={"workspace-folder"+(!draftBox&&!bin&&!team&&!recent&&scope===name?" selected":"")}
      data-icon={icon}
      aria-pressed={!draftBox&&!bin&&!team&&!recent&&scope===name} data-workspace={typeof name==="string"?name:undefined}
      data-drag-over={dropTarget===key?"true":undefined} onClick={()=>{if(name&&!p.picking)p.navigate(name);else personal(name);}}
      onDragOver={e=>dragOver(e,name,key)} onDragLeave={()=>setDropTarget(undefined)} onDrop={e=>drop(e,name)}>
      <Icon name={icon} size={17}/><span title={label}>{label}</span>
      <small title={count===undefined?(failed?"파일 수 확인 실패":"파일 수 확인 중"):undefined}>{count??"—"}</small>
    </button>;
  }
  const empty=!showDrafts&&!loading&&!failed&&!term&&!filtered&&!scoped.length&&!(scope===undefined&&searchAll);
  const mainDocs=summary?.documents??[];
  const library=useRef<HTMLElement>(null);
  useLayoutEffect(()=>{
    const el=library.current,body=el?.closest(".panel-body");
    if(!body||!el||p.picking)return;
    const positions=scrollPositions.get(p.filters)??new Map<string,number>();
    scrollPositions.set(p.filters,positions);
    const key=JSON.stringify([context,scope,team,bin,recent,draftBox,draftQuery,term,kind,status,order]);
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
  },[p.filters,p.picking,scope,team,bin,recent,draftBox,draftQuery,term,kind,status,order]);
  const canLink=!!home&&!!p.currentChat&&summary&&!summary.chats.some(c=>c.id===p.currentChat);
  const siblings=children.get(menu?.space.parent??"")??[];
  const menuIndex=siblings.findIndex(s=>s.name===menu?.space.name);
  const search=<div className="desk-search">
    {paged&&<label><Icon name="search" size={17}/><input type="search" ref={searchField} onKeyDown={e=>{if(e.key==="Escape"&&query){e.stopPropagation();e.preventDefault();clearSearch();}}}
      aria-label="파일명 또는 본문 검색" placeholder={home?"이 공간에서 파일명 또는 본문 검색":"파일명 또는 본문 검색 (임시본은 파일명만)"}
      maxLength={256} value={query} onChange={e=>setQuery(e.currentTarget.value)}/></label>}
    <button className="secondary" aria-label="지원 형식" onClick={()=>showFormats(true)}>？ 지원 형식</button>
    {p.picking&&scope!==null&&<button className="secondary" disabled={!canUpload} onClick={()=>filePicker.current?.click()}>파일 올리기</button>}
  </div>;
  const inHeader=p.header&&!p.picking;
  return <section id="library" ref={library} className={(spaces||p.teams)?"workspace-library":undefined}>
    {preview&&<Modal title="한 문서로 묶을까요?" variant="organize" close={()=>setPreview(undefined)}>
      <div className="panel-body">
        <small>묶은 후 표시할 파일명</small>
        <h3 style={{overflowWrap:"anywhere"}}>{preview.versions[0].name}</h3>
        <p>최근 등록순으로 표시합니다. 기존 버전 번호와 파일 내용은 유지되며, 나중에 다시 분리할 수 있습니다.</p>
        <ol style={{maxHeight:"35vh",overflow:"auto",overflowWrap:"anywhere"}}>
          {preview.versions.map((v,i)=><li key={i}>{v.name} · v{v.version} {v.created&&fileTime(v.created*1000)}</li>)}
        </ol>
        <div className="organize-actions">
          <button data-initial-focus onClick={()=>setPreview(undefined)}>취소</button>
          <button className="primary" disabled={blocked} onClick={()=>versions.change(preview.doc,"apply_merge",preview.others)}>문서 묶기</button>
        </div>
      </div>
    </Modal>}
    {formats&&<Modal title="지원 파일 형식" variant="desk-formats" close={()=>showFormats(false)}>
      <div className="panel-body"><FormatsBody/></div></Modal>}
    {!p.picking&&<div className="desk-heading">
      <div>{inSpace&&<nav className="space-path" aria-label="상위 업무공간">
        <button onClick={()=>p.navigate(undefined,true)}>내 업무공간</button>
        {path.slice(0,-1).map(w=><span key={w.name}> › <button onClick={()=>p.navigate(w.name)}>{w.title||w.name}</button></span>)} ›
      </nav>}
      <h3><Icon name={inSpace||overviewMode?"folder":"cabinet"}/>{overviewMode?"내 업무공간":inSpace?workspaceTitle(spaces,selectedSpace):"문서함"}</h3>
      {inSpace&&home&&active&&discovery(active)}
      {!inSpace&&<small>{overviewMode?"공간별로 대화와 문서를 모아 보고 자동 참조 범위를 설정하세요.":"모든 업무공간과 미분류 문서를 한곳에서 관리하세요."}</small>}</div>
      <div className="desk-buttons">
      {overviewMode?<button className="primary" disabled={blocked} onClick={()=>editWorkspace("create")}><Icon name="plus"/>새 업무공간</button>:<>
        {home&&p.resumePlan&&<button className="secondary" disabled={blocked} onClick={()=>p.resumePlan?.(home)}>주간계획으로 돌아가기</button>}
        {home&&<button className="primary" disabled={blocked} onClick={()=>p.ask(home)}><Icon name="chat"/>이 공간으로 AI 대화</button>}
        {!team&&!bin&&!draftBox&&scope!==null&&p.createDocument&&<button className={home?"secondary":"primary"} disabled={blocked} onClick={()=>p.createDocument?.(uploadScope)}><Icon name="plus"/>새 한글 문서</button>}
        {home&&active&&p.teams&&<button className="secondary" disabled={blocked} onClick={()=>active.shared?invite({workspace:active.name}):openInvitation({name:active.title||active.name,workspace:active.name})}><Icon name="people"/>{active.shared?"공유 관리":"업무공간 초대"}</button>}
        {!team&&!bin&&!draftBox&&!home&&scope!==null&&<button className="secondary" disabled={!canUpload} onClick={()=>filePicker.current?.click()}><Icon name="upload"/>파일 올리기</button>}
        {home&&active&&<button aria-label="업무공간 옵션" className="secondary" onClick={e=>setMenu({space:active,anchor:e.currentTarget})}><Icon name="dots"/></button>}
      </>}
      </div>
    </div>}
    {!inSpace&&!overviewMode&&<nav className="box-tabs" aria-label="파일 보기">
      <button aria-pressed={recent&&!team} onClick={()=>personal(undefined,"recent")}><Icon name="clock"/>최근 파일</button>
      <button aria-label="모든 파일" aria-pressed={!recent&&!team&&!bin&&!draftBox&&scope!==""} onClick={()=>personal(undefined)}><Icon name="file"/>모든 파일<small>{total()}</small></button>
      <button aria-label="미분류" aria-pressed={!recent&&!team&&!bin&&!draftBox&&scope===""} onClick={()=>personal("")} onDragOver={e=>dragOver(e,"","space:")} onDrop={e=>drop(e,"")}><Icon name="folder"/>미분류<small>{total("")}</small></button>
      {p.resumeDraft&&!p.picking&&<button aria-label="임시 문서함" aria-pressed={draftBox&&!team} onClick={openDraftBox}><Icon name="editor"/>임시 문서함{draftStatus==="ready"&&recovery&&<small>{drafts.length}</small>}</button>}
      {p.teams&&!p.picking&&<button aria-pressed={!!team} onClick={()=>inbox()}><Icon name="people"/>공유 문서함</button>}
      {paged&&!p.picking&&<button aria-pressed={bin&&!team} onClick={()=>personalBin()}><Icon name="trash"/>휴지통</button>}
    </nav>}
    {editing&&<Modal title={editing==="rename"?"업무공간 이름 변경":"새 업무공간"} close={()=>setEditing(undefined)}>
      <div className="panel-body">{nameForm(0)}{error&&<p role="alert">{error}</p>}</div></Modal>}
      {menu&&menuIndex>=0&&<Popover anchor={menu.anchor} label="업무공간 옵션" close={()=>setMenu(undefined)}>
        <button onClick={()=>editWorkspace("create",menu.space)}><Icon name="plus" size={16}/>하위 업무공간 만들기</button>
        <button onClick={()=>editWorkspace("rename",menu.space)}><Icon name="pen" size={16}/>이름 변경</button>
        {siblings.length>1&&<>
          <button disabled={menuIndex===0} onClick={()=>reorder(menu.space.name,siblings[menuIndex-1].name,false)}><Icon name="up"/>위로 이동</button>
          <button disabled={menuIndex===siblings.length-1} onClick={()=>reorder(menu.space.name,siblings[menuIndex+1].name,true)}><Icon name="down"/>아래로 이동</button>
        </>}
        <button className="danger" onClick={()=>deleteWorkspace(menu.space)}><Icon name="trash" size={16}/>삭제</button>
      </Popover>}
    {team&&!!pins.length&&<div className="desk-buttons">{pins.map(pin=><button className="secondary" key={pin.id} onClick={()=>inbox(pin.id)}><Icon name="people"/>{pin.title}</button>)}</div>}
    {overviewMode&&<>
      {missingSpace&&<p role="status">이 공간을 찾을 수 없어 내 업무공간 목록을 표시합니다.</p>}
      {error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
      {countError&&<button className="team-link" onClick={()=>retryCount(n=>n+1)}>대화 수 다시 불러오기</button>}
      {failed&&pageError}
      {p.experience}
      {!spaces?.length&&!p.experience&&<p className="files-empty">아직 업무공간이 없습니다. 새 업무공간을 만들어 보세요.</p>}
      <div className="space-grid">{spaces?.map(w=><article key={w.name}>
        <button className="space-open" onClick={()=>p.navigate(w.name)}>
          <Icon name={w.shared?"people":"folder"} size={26}/>
          <strong>{w.title||w.name}</strong><Icon name="right"/>
          {w.parent&&<small>{workspaceTitle(spaces,w.parent)} 하위 공간</small>}
          <span>문서 {total(w.name)??"—"}개 · 대화 {chatCounts?.[w.name]??"—"}개</span>
        </button>
        {discovery(w)}
        <div className="desk-buttons"><button className="secondary" onClick={()=>p.navigate(w.name)}>공간 열기</button>
          <button disabled={blocked} className="secondary" onClick={()=>p.ask(w.name)}>AI 대화</button></div>
      </article>)}</div>
    </>}
    {!overviewMode&&(team&&p.teams&&!p.picking?<Teams cancelPublish={()=>p.switchLibrary(false)} modelLabel={p.modelName(p.model)??p.model} model={p.model} goChat={p.goChat} backToSearch={origin?()=>p.switchLibrary(false):undefined} key={JSON.stringify([view,p.link?.team,p.link?.doc,p.link?.source])} pins={pins} changed={()=>bump(n=>n+1)} client={p.teams} invitations={p.invitations} link={p.link} publish={team===true?undefined:team}/>:
    draftBox&&recovery?<div className="workspace-files">
      <div className="file-toolbar">
        <h3>임시 문서함 <small>저장 전 작업본</small></h3>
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
        {draftStatus==="ready"&&!folderDrafts.length&&<p>{needle?"일치하는 임시본이 없습니다.":"임시본이 없습니다. 온편집에서 내용을 수정한 뒤 자동 저장이 끝나면 여기에 표시됩니다."}</p>}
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
            <ul>{discarding.map(d=><li key={d.slot}>{d.originalName??d.name} · {fileTime(d.touched)}</li>)}</ul>
          </div>
          <div className="draft-tools">
            <button className="secondary" disabled={blocked} onClick={()=>confirmDiscard([])}>취소</button>
            <button className="primary" disabled={blocked} onClick={()=>void perform(discardSelected)}>영구 삭제</button>
          </div>
        </Modal>}
        {(sortDrafts?[...folderDrafts].sort((a,b)=>a.name.localeCompare(b.name,"ko")):folderDrafts).map(draftRow)}
      </div>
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
    <div className="workspace-files" onDragOver={e=>{if(e.dataTransfer.types.includes("Files"))dragOver(e,scope===null?null:uploadScope,"files");}}
      onDragLeave={e=>{if(!(e.relatedTarget instanceof Node)||!e.currentTarget.contains(e.relatedTarget))setDropTarget(undefined);}}
      onDrop={e=>{if(e.dataTransfer.types.includes("Files"))drop(e,scope===null?null:uploadScope);}} data-drag-over={dropTarget==="files"?"true":undefined}>
      {!home&&p.resumePlan&&spaces&&<p className="workspace-feedback">
        주간계획에 쓸 자료는 업무공간을 선택하거나 새로 만든 뒤 올려 주세요.
      </p>}
      {feedback.toast}
      {!!error && <p className="workspace-feedback" role="alert">{error}</p>}
      {!!notice && <p className="workspace-feedback" role="status">{notice}</p>}
      {home&&active&&<div className="space-memo"><div><h4>업무 메모</h4></div>
      {p.teams&&<WorkspaceNote key={home} client={p.teams} target={{space:home}} ask={p.discover&&!blocked?task=>p.ask(home,task):undefined}/>}</div>}
      {home&&!!children.get(home)?.length&&<section className="hub-children"><h4>하위 업무공간</h4>
        <div>{children.get(home)?.map(child=>folder(child.name,child.title||child.name,total(child.name)))}</div>
      </section>}
      {active?.shared&&<p className="workspace-feedback">새로 올리는 파일도 이 업무공간 구성원에게 공유됩니다.</p>}

      {home&&<section className="space-conversations">
        <h4>이 공간의 대화 {summary&&<small>{summary.chats.length}</small>}</h4>
        {!summary&&!error&&<span>대화 불러오는 중…</span>}
        {summary&&!summary.chats.length&&<small>아직 연결된 대화가 없습니다.</small>}
        <div>{summary?.chats.map(c=><div key={c.id}>
          <button onClick={()=>p.goChat(c.id)}><Icon name="chat" size={16}/><span>{c.title}</span><small>{localTime(c.updated*1000)}</small></button>
          {summary.manual.includes(c.id)&&<button className="team-link" onClick={()=>linkItem(undefined,c.id,false)}>연결 해제</button>}</div>)}</div>
        {canLink&&<button className="team-link" disabled={blocked} onClick={()=>linkItem(undefined,p.currentChat)}>＋ 현재 대화 연결</button>}
      </section>}
      {home&&summary&&!term&&!filtered&&<>
        {summary.reviews.length>0&&<details className="hub-feedback">
          <summary>검토 중이거나 미해결 의견이 있는 문서 {summary.reviews.length}개</summary>
          {summary.reviews.map(r=><button key={r.doc} className="hub-line" onClick={()=>p.switchLibrary(true,r)}>
            <Icon name="chat"/><span>{r.name}</span><small>{r.reviewing?"검토 중 · ":""}미해결 의견 {r.notes}개</small><Icon name="right"/></button>)}
        </details>}
        {(summary.decisions.length>0||!!summary.pins.length)&&<details className="space-highlights">
          <summary>주요 문서와 결정사항</summary>
          {mainDocs.map(d=><button key={d.id} className="hub-line" onClick={()=>/\.hwpx?$/i.test(d.name)&&p.open?openFile(p,d):p.download(d)}>{d.name} · v{d.version}</button>)}
          {summary.decisions.length>0&&<section><h4>결정사항</h4>
            {summary.decisions.map(d=><button key={d.id} className="hub-line" onClick={()=>p.origin(d.source)}>
              <span>{d.body}<small>{new Date(d.updated*1000).toLocaleDateString("ko-KR",{timeZone:"Asia/Seoul"})} · 근거 대화 열기</small></span></button>)}
          </section>}
        </details>}
      </>}
      {home&&<div className="space-files-heading"><h4>이 공간의 파일</h4>
        <button className="secondary" disabled={!canUpload} onClick={()=>filePicker.current?.click()}><Icon name="upload" size={16}/>파일 올리기</button>
      </div>}
      <div className="desk-toolbar">
        {inHeader?createPortal(search,p.header!):search}
          <input type="file" aria-label="업무공간 파일 첨부" ref={filePicker} hidden multiple disabled={!canUpload||scope===null} onChange={e=>{
            const files=Array.from(e.currentTarget.files??[]);e.currentTarget.value="";uploadFiles(files,uploadScope);
          }}/>
        {paged&&<div className="box-filter">
          {Object.entries({all:"전체",hancom:"한글 문서",confirmed:"확정본",shared:"공유 중",allowed:"AI 허용",blocked:"AI 차단",archived:"보관"}).map(([value,label])=>
            <button key={value} aria-pressed={value==="hancom"?kind==="hancom":kind==="all"&&status===value}
              onClick={()=>{filter(value==="hancom"?value:"all");filterStatus(value==="hancom"?"all":value);}}>{label}</button>)}
          {!home&&spaces&&<select aria-label="소속 공간 필터" value={scope===undefined?"*":scope===null?"-":":"+scope}
            onChange={e=>{const v=e.target.value;setSelectedSpace(v==="*"?undefined:v==="-"?null:v.slice(1));}}>
            <option value="*">소속: 전체 공간</option><option value=":">미분류</option>
            {spaces.map(w=><option value={":"+w.name} key={w.name}>{w.title||w.name}</option>)}
            {!!total(null)&&<option value="-">원래 대화만</option>}
          </select>}
          <select aria-label="파일 정렬" value={order} onChange={e=>sort(e.target.value)}>
            <option value="latest">최신순 ↓</option><option value="oldest">오래된순 ↑</option>
          </select>
          {!p.picking&&<div className="desk-layout">
            <button aria-pressed={layout==="cards"} onClick={()=>setLayout("cards")}><Icon name="tiles"/>카드</button>
            <button aria-pressed={layout==="list"} onClick={()=>setLayout("list")}><Icon name="rows"/>목록</button>
          </div>}
        </div>}
        {p.picking&&p.paged&&<div className="batch-tools">
          <span>여러 버전 선택 · {basket.length}개</span>
          {basket.map(d=><button key={d.id} disabled={blocked} onClick={()=>toggle(d)} aria-label={d.name+" v"+d.version+" 선택 해제"}>{d.name} v{d.version} ×</button>)}
          <button className="primary" disabled={blocked||!basket.length||p.web} onClick={addBatch}>선택한 {basket.length}개 첨부</button>
        </div>}

        {(!!term||filtered||loading||p.picking) && <div className="file-filters">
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
      {p.teams && searchBoth && !filtered && <SharedHits picking={p.picking} listed={new Set(visible.map(group=>group[0]).filter(d=>d.sharedTeam&&d.sharedDoc).map(d=>d.id))} key={JSON.stringify([term,latest])}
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
      {recent&&!term&&!filtered&&scope===undefined&&p.historyFiles&&<RecentEdits key={p.historyFiles[0]?.key} files={p.historyFiles} settings={p}/>}
      {empty&&scope!==null&&<div className="files-empty"><strong>저장된 파일이 없습니다</strong><span>파일을 끌어 놓거나 파일 올리기를 선택하세요.</span></div>}
      <div className={p.picking?"picker-results":"doc-grid "+layout}>
      {visible.map(history=><FileHistory key={history[0].historyToken??history[0].id} doc={history[0]} hit={page.hits?.[history[0].id]} versions={versions}
        library={{...p,operationError:error,batch:p.picking&&paged?{items:basket,toggle}:undefined,blocked,remove:id=>perform(()=>p.remove(id)),archiveFile:paged&&!p.picking?d=>void perform(async()=>{
          await p.manage("/workspace-hub/archive","PUT",{source:d.id,enabled:!d.archived});
          setNotice(d.archived?"보관 표시를 해제했습니다.":"보관으로 표시했습니다. 공유 및 AI 검색 설정은 유지됩니다.");
        }):undefined,inFolder:scope!==undefined,featured:summary?.pins,togglePin:home&&summary?d=>linkItem(d.id,undefined,!summary.pins.includes(d.series??d.id)):undefined,invite:p.teams?d=>d.sharedTeam?p.switchLibrary(true,{team:d.sharedTeam,doc:"",source:""}):openInvitation({source:d.id,name:d.name}):undefined,share:p.teams?d=>p.switchLibrary(d):undefined}} history={history} canMove={canMove} move={moveFile} dragStart={dragStart} dragEnd={clearDrag}/>)}
      </div>
      {recent&&!term&&(allRows.length>20||page.more)&&<button className="secondary" onClick={()=>personal(scope)}>모든 파일에서 더 보기</button>}
      {(!recent||!!term) && page.more && !failed && <button className="secondary" ref={page.marker} onClick={page.next}>다음 문서 보기</button>}
      {!p.picking&&!paged&&p.children}
    </div>)}
  </section>;
}

function openHint(p:Props){
  return p.web?"웹 검색을 끈 뒤 문서를 열 수 있습니다.":p.blocked?"현재 작업이 끝나면 열 수 있습니다.":"온편집에서 열기";
}

function openFile(p:Props,d:Doc) {
  if(!p.open || p.blocked || p.web)return;
  p.remember([d]);
  p.open(d);
}

function quickActions(p: Props, d: Doc) {
  return <>
    {p.open && /\.hwpx?$/i.test(d.name) &&
      <button className="icon-btn file-open" title={openHint(p)} aria-label={"온편집에서 열기"+" · "+d.name+" v"+d.version} disabled={p.blocked || p.web}
        onClick={()=>openFile(p,d)}><Icon name="editor"/>온편집</button>}
    {p.invite&&(!d.newest||d.newest===d.id)&&d.workspace!==null&&<button className="icon-btn file-collab" title={/\.hwpx$/i.test(d.name)?"공동편집":"파일 공유"} aria-label={(/\.hwpx$/i.test(d.name)?"공동편집":"파일 공유")+" · "+d.name}
      disabled={p.blocked} onClick={()=>p.invite?.(d)}><Icon name="people" size={17}/>{d.sharedTeam?"공유 관리":"공유 초대"}</button>}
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
  const [inspecting,inspect]=useState(false);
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
    }).catch(()=>{if(active)setError("버전을 불러오지 못했습니다. 닫은 뒤 다시 열어 주세요.");});
    return ()=>{active=false;};
  },[expanded,rows,read,d.id,d.historyToken,props.library.paged]);
  if(!props.library.picking)return <DocumentCard {...props} hit={hit} history={history} error={error}
    inspecting={inspecting} close={()=>{inspect(false);setExpanded(false);setComparing(false);}}
    open={()=>{inspect(true);if(multiple)setExpanded(true);}}/>;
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

const FileRow = memo(function FileRow({doc:d, library:p, history, children}:
    Row & {history:Doc[];children?:ReactNode}) {

  const multiple=(d.editions??history.length)>1;
  const {attached,restricted,canAttach,summary,reason,scopeIssue}=fileAccess(p,d);
  const disabled=p.blocked || attached || !canAttach;
  const attach=()=>{if(p.batch?.items.length){p.batch.toggle(d);return;}p.remember([d]);p.attach(d.id);};
  const label = restricted ? "AI 사용 차단됨" : attached ? "첨부됨" : d.newest && d.newest!==d.id ? "대화에 첨부 (이전 버전 v"+d.version+")" : "대화에 첨부";
  const {label:status, detail} = fileStatus(d);
  const subtitle=p.paged||d.status!=="extracted"?status:d.pending?"첨부 시 사용":d.approved?"AI 검색가능":status;
  return <div className={"data-row file-entry"+(p.picking?" attachment-choice":"")}>
    <div className="file-line">
      {p.batch&&<input type="checkbox" aria-label={d.name+" v"+d.version+" 선택"} checked={p.batch.items.some(item=>item.id===d.id)} disabled={disabled} onChange={()=>p.batch?.toggle(d)}/>}
      <FileIcon name={d.name}/>
      <div className="file-caption">
        <button type="button" className="file-title-open" disabled={disabled} onClick={attach}>
          <b title={d.name}>{d.name}</b>
        </button>
        <div className="file-caption-meta">
          {children}
          {!!d.archived&&<span className="hub-state">보관</span>}
          {!d.final&&d.id===d.newest&&d.reviewing&&<span className="hub-state">검토 중</span>}
          {d.final && <span className="version-final">확정본</span>}
          {multiple && <small>{d.newest===d.id?"최신본":"이전 버전"} · {d.created && fileTime(d.created*1000)}</small>}
          <small>{p.spaces && !p.inFolder && workspaceTitle(p.spaces,fileWorkspace(d))+" · "}v{d.version} · {subtitle}</small>
          {detail&&<details className="file-warning"><summary>⚠ 원본 확인 필요</summary><small>{detail}</small></details>}
          {p.paged&&<small>{summary}</small>}
          {reason&&<small>{reason}</small>}
          {d.collectionRoles&&<small>{collectionRole(d)}</small>}
        </div>
      </div>
      <div className={p.picking?"file-quick picking":"file-quick"}>

        {p.picking&&scopeIssue&&d.workspace&&p.spaces?.some(s=>s.name===d.workspace)&&<button className="team-link" onClick={()=>p.ask(d.workspace!)}>{p.spaces?.find(s=>s.name===d.workspace)?.name}에서 새 대화 시작</button>}
        {p.picking&&restricted&&p.directChat&&<button title={scopeIssue||undefined} disabled={p.blocked||!!scopeIssue} onClick={()=>p.permit(d.id,true)}>사용 차단 해제</button>}
        {!p.batch?.items.length&&<button className="file-attach" aria-label={label+" · "+d.name+" v"+d.version} title={reason||d.name+" · "+label}
          disabled={disabled} onClick={attach}><Icon name={attached ? "check" : "clip"} size={17}/>
          <span>{label}</span></button>}
      </div>
    </div>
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

function RecentEdits({files,settings:p}:{files:RecentDocument[];settings:Props}){
  const [more,extend]=useState<RecentDocument[]>([]);
  const [state,change]=useState<"ready"|"loading"|"failed">("ready");
  const items=files.filter(d=>d.recent!==false).concat(more);
  const last=items.at(-1);
  if(!last)return null;
  return <details className="recent-edits">
    <summary>최근 편집 · {items.length}{last.more?"+":""}개</summary>
    {items.map(d=><div className="hub-line" key={d.key}>
      <button className="recent-open" disabled={p.blocked} onClick={()=>p.visitFile(d)}>
        <FileIcon name={d.name}/><span>{d.name}<small>{d.team?"공동편집":"내 문서"} · {fileTime(d.touched)}</small></span>
      </button>
      <button className="icon-btn" disabled={p.blocked} aria-pressed={d.pinned} aria-label={d.name+(d.pinned?" 고정 해제":" 고정")}
        onClick={()=>p.pinRecent(d,!d.pinned)}><Icon name="pin"/></button>
    </div>)}
    {last.more&&<button className="secondary" disabled={state==="loading"} onClick={async()=>{
      change("loading");
      try{extend([...more,...await p.olderDocuments(last)]);change("ready");}catch{change("failed");}
    }}>{state==="failed"?"다시 시도":"최근 편집 더 보기"}</button>}
  </details>;
}

type DetailProps=Row & {history:Doc[]};
function DocumentCard(props:DetailProps & {hit?:LibraryHit;error:string;inspecting:boolean;open:()=>void;close:()=>void}){
  const {doc:d,library:p,hit,history,error}=props;
  const {restricted,canAttach,attached,reason}=fileAccess(p,d);
  const editable=p.open&&/\.hwpx?$/i.test(d.name);
  const older=d.newest&&d.id!==d.newest;
  const ext=d.name.includes(".")?d.name.split(".").pop()!.toUpperCase():"파일";
  const location=workspaceTitle(p.spaces,fileWorkspace(d));
  const state=d.final?"확정본":d.archived?"보관":d.sharedTeam?"공유 중":d.reviewing?"검토 중":older?"이전 버전":d.confirmed?"이전 버전 확정":"";
  const warning=fileStatus(d).detail;
  const modified=d.created?shortDate.format(d.created*1000):"";
  const picture=/\.(png|jpe?g|webp)$/i.test(d.name);
  const prior=p.historyFiles?.find(r=>r.source===d.id||!!r.team&&r.team===d.sharedTeam&&r.doc===d.sharedDoc);
  return <article className="document-tile" data-final={!!d.final} draggable={props.canMove}
    onDragStart={ev=>props.dragStart(ev,d)} onDragEnd={props.dragEnd}>
    <button className="tile-face" onClick={props.open} aria-haspopup="dialog" aria-label={d.name+" v"+d.version+" 상세 정보 및 관리"}>
      <span className="doc-preview" data-picture={picture} aria-hidden="true"><CardPreview key={d.id} id={picture||/\.(hwpx|pdf)$/i.test(d.name)?d.id:""} read={p.read}/><em>{ext}</em>{state&&<strong>{state}</strong>}</span>
      <span className="tile-data">
        <strong title={d.name}>{d.name}</strong>
        <span><span title={location}><Icon name="folder" size={14}/>{location}</span>
          <small title={d.created?fileTime(d.created*1000):undefined}>{older?"이전 ":""}v{d.version}{modified&&" · "+modified}</small></span>
        {hit&&<small className="library-hit">{hit.kind==="name"?"파일명 일치":"본문 일치"}{hit.match&&<> · {hit.before}<mark>{hit.match}</mark>{hit.after}</>}</small>}
        {warning&&<small className="tile-warning" title={warning}>⚠ 원본 확인 필요</small>}
      </span>
    </button>
    {!p.picking&&p.historyFiles&&/\.hwpx$/i.test(d.name)&&(prior||(!older&&!d.sharedTeam))&&
      <button className="icon-btn document-pin" disabled={p.blocked} aria-pressed={!!prior?.pinned}
        aria-label={d.name+(prior?.pinned?" 사이드바 고정 해제":" 사이드바 고정")}
        title={prior?.pinned?"사이드바 고정 해제":"사이드바 고정"}
        onClick={()=>p.pinRecent(prior??{key:"source-"+d.id,name:d.name,pinned:false,touched:0},!prior?.pinned)}>
        <Icon name="pin" size={16}/></button>}
    <div className="tile-foot">
      <button className="ai-grant" data-limited={restricted||!!d.pending} onClick={props.open}
        title={reason||"AI 사용 범위 확인"}>{restricted?"AI 차단":d.pending?"첨부 시 허용":"AI 허용"}</button>
      {editable?<button className="file-open" title={openHint(p)} disabled={p.blocked||p.web} onClick={()=>openFile(p,d)}
        aria-label={"온편집에서 열기 · "+d.name+" v"+d.version}>온편집</button>:
        <button aria-label={"원본 다운로드 · "+d.name+" v"+d.version} onClick={()=>p.download(d)}>다운로드</button>}
      <button className="file-attach" title={reason||(restricted?"AI 사용 차단을 해제한 뒤 첨부할 수 있습니다.":"대화에 첨부")}
        aria-label={(restricted?"AI 사용 차단됨 · ":"대화에 첨부 · ")+d.name+" v"+d.version} disabled={p.blocked||!canAttach||attached}
        onClick={()=>{p.remember([d]);p.attach(d.id);}}>{restricted?"첨부 차단":attached?"첨부됨":"첨부"}</button>
    </div>
    {props.inspecting&&<Inspector {...props} recent={prior} error={error} history={history}/>}
  </article>;
}

function Inspector(props:DetailProps & {recent?:RecentDocument;error:string;close:()=>void}){
  const {doc,history,library:p,close,error,recent}=props;
  const [tab,select]=useState("개요 · AI 설정");
  const [chosen,choose]=useState(doc.id);
  const [compare,toggle]=useState(false);
  const d=history.find(h=>h.id===chosen)??doc;
  const multiple=(doc.editions??history.length)>1;
  const {attached,canAttach,reason,restricted}=fileAccess(p,d);
  const ready=!error&&history.length===(doc.editions??history.length);
  return <Modal title="문서 상세" variant="file-drawer" close={close}>
    <div className="panel-body">
      <h3>{d.name}</h3>
      {p.operationError&&<p role="alert">{p.operationError}</p>}
      <p>{workspaceTitle(p.spaces,fileWorkspace(d))} · v{d.version} {d.final?"· 확정본":d.newest&&d.newest!==d.id?"· 이전 버전":""} {d.created? " · "+fileTime(d.created*1000):""}</p>
      <div className="drawer-tabs">{["개요 · AI 설정","버전 관리","관리 · 공유"].map(name=>
        <button key={name} aria-pressed={tab===name} onClick={()=>select(name)}>{name}</button>)}</div>
      {tab==="버전 관리"&&<>
        {error?<p role="alert">{error}</p>:!ready?<p role="status">버전 불러오는 중…</p>:multiple&&<>
          <div className="edition-list">{history.map(h=><button key={h.id} aria-pressed={d.id===h.id} onClick={()=>choose(h.id)}>
            <b>v{h.version}</b><span>{h.name}</span>
            <small>{h.newest===h.id?"최신본":"이전 버전"}{h.final&&" · 확정본"}{h.created&&" · "+fileTime(h.created*1000)}</small>
          </button>)}</div>
          {doc.historyToken&&<button className="secondary" aria-expanded={compare} onClick={()=>toggle(!compare)}>{compare?"비교 닫기":"변경 내용 비교"}</button>}
          {compare&&<Comparison history={history} read={props.versions.read}/>}
        </>}
        {ready&&d.historyToken&&d.workspace!==null&&<small className="version-help">확정본 지정은 선택 사항입니다. AI 검색은 문서의 AI 사용 설정과 대화의 검색 범위에 따릅니다.</small>}
        {ready&&(d.historyToken&&d.workspace!==null?<VersionTools key={d.id} doc={d} history={history} disabled={p.blocked} allowUpload={!p.web} {...props.versions}/>:<p>이 파일은 버전 관리가 지원되지 않습니다.</p>)}
      </>}
      {tab==="개요 · AI 설정"&&<FileInfo key={d.id} d={d} p={p}/>}
      {tab==="관리 · 공유"&&<ManageFile key={d.id} {...props} doc={d} recent={recent}/>}
      <div className="drawer-quick">
        {quickActions(p,d)}
        <button className="secondary" disabled={p.blocked||!canAttach||attached} title={reason||undefined}
          onClick={()=>{p.remember([d]);p.attach(d.id);}}>{restricted?"AI 사용 차단됨 · 해제 후 첨부":attached?"첨부됨":"대화에 첨부"} · v{d.version}</button>
      </div>
    </div>
  </Modal>;
}
function FileInfo({d,p}:{d:Doc;p:Props}){
  const {summary,reason}=fileAccess(p,d);
  const {label:status,detail}=fileStatus(d);
  // Load index details only when opened.
  const [index,setIndex]=useState<FileIndex>();
  useEffect(()=>{
    if(!p.paged)return;
    let active=true;
    void p.read("/files/"+d.id+"/index","GET",undefined)
      .then(value=>{if(active)setIndex(value as FileIndex);})
      .catch(()=>{if(active)setIndex(undefined);});
    return ()=>{active=false;};
  },[p.read,p.paged,d.id]);
  useEffect(()=>{
    if(!index?.scan?.remaining)return;
    const id=setTimeout(()=>{
      void p.read("/files/"+d.id+"/index","GET",undefined).then(value=>{
        const next=value as FileIndex;
        setIndex(next);
        if(!next.scan?.remaining)return p.read("/account/library/lookup","POST",{ids:[d.id]}).then(rows=>p.remember(rows as Doc[]));
      }).catch(()=>setIndex(undefined));
    },4000);
    return ()=>clearTimeout(id);
  },[index,d.id,p.read,p.remember]);

  return <div className="drawer-info">
    {detail&&<div className="tile-warning">{detail}</div>}
    {reason&&<small>{reason}</small>}
    {d.collectionRoles&&<small>{collectionRole(d)}</small>}
        <small>{status}{d.restored?" · 이전 버전 복원":d.saved?" · 온편집 저장":""}</small>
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
        </div>
        {!!index?.scan?.remaining && <small role="status">문자 인식 중 · {index.scan.remaining}쪽 남음</small>}
        {!!index?.scan?.failed && !index.scan.remaining && <div>
          인식하지 못한 쪽 {index.scan.pages.join(", ")}{index.scan.failed>20?" 외 "+(index.scan.failed-20)+"쪽":""}
          <button disabled={p.blocked||!d.approved} onClick={()=>void p.manage("/files/"+d.id+"/ocr","POST")
            .then(()=>p.read("/files/"+d.id+"/index","GET",undefined)).then(v=>setIndex(v as FileIndex))
            .catch(()=>setIndex(undefined))}>실패한 쪽만 다시 읽기</button>
        </div>}

  </div>;
}
function ManageFile({doc:d,library:p,canMove,move,history,recent}:DetailProps & {recent?:RecentDocument}){
  const [moving,setMoving]=useState(false);
  const multiple=(d.editions??history.length)>1;
  return <div className="drawer-tools">
    {d.sharedTeam&&<button onClick={()=>p.switchLibrary(true,{team:d.sharedTeam!,doc:d.sharedDoc??"",source:d.id})}>공유 문서함 열기</button>}
    {recent&&recent.source===d.id&&<button disabled={p.blocked} onClick={()=>p.pinRecent(recent,!recent.pinned)}>{recent.pinned?"사이드바 고정 해제":"사이드바 고정"}</button>}
          {p.spaces && !d.sharedTeam && (!d.newest || d.newest===d.id) && <button aria-expanded={moving} onClick={()=>setMoving(!moving)}>이동</button>}
          {p.archiveFile&&(d.archived?<button disabled={p.blocked} onClick={()=>p.archiveFile?.(d)}>보관 해제</button>:
            <ConfirmAction key={"archive"+d.id} title="문서를 보관할까요?" action="보관" disabled={p.blocked}
              description={d.name+" · v"+d.version+"을 보관해도 "+(d.sharedTeam?"기존 공유 대상의 접근 권한":"현재 접근 권한")+"과 AI 검색 "+(d.approved?"허용":"제한")+" 상태는 유지됩니다."}
              run={()=>p.archiveFile?.(d)}>보관</ConfirmAction>)}
          {p.togglePin&&d.id===d.newest&&<button disabled={p.blocked} onClick={()=>p.togglePin?.(d)}>{p.featured?.includes(d.series??d.id)?"주요 문서 해제":"주요 문서 고정"}</button>}
          {p.share&&<button disabled={p.blocked} onClick={()=>p.share?.(d)}>팀 공간에 복사</button>}
        {moving && p.spaces && (!d.newest || d.newest===d.id) && <label className="file-workspace-move">업무공간 이동
          <select aria-label={d.name+" 업무공간 이동"} disabled={!canMove} value={fileWorkspace(d)??"__original_only__"}
            onChange={e=>move(d,e.target.value)}>
            {fileWorkspace(d)===null && <option value="__original_only__" disabled>원래 대화만</option>}
            <WorkspaceOptions spaces={p.spaces}/>
          </select></label>}
          {d.sharedTeam?<small>이동·삭제하려면 공유 관리에서 먼저 공유를 종료하세요.</small>:<ConfirmAction key={d.id} danger label={d.name+" v"+d.version+" 삭제"}
            title={p.paged?"v"+d.version+(/[013678]$/.test(String(d.version))?"을":"를")+" 휴지통으로 옮길까요?":"이 버전만 삭제할까요?"}
            description={d.name+(p.paged?" · 복구 전까지 AI 검색과 원본 열기가 중단됩니다.":" · 이전 대화에서도 원본을 열 수 없게 됩니다.")}
            action={p.paged?"휴지통으로 이동":"삭제"} disabled={p.blocked} run={()=>p.remove(d.id)}>
            {multiple?"이 버전 삭제":"삭제"}</ConfirmAction>}

  </div>;
}
