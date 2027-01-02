import {Experience} from "./Experience";
import {WorkHistory} from "./WorkHistory";
import {ConfirmAction} from "./ConfirmAction";
import {IntakeClaim} from "./FormIntake";
import {FormAgent,useAgentPins,type FormStart} from "./FormAgent";
import {AlertCenter, useAlerts} from "./AlertCenter";
import {workspaceRequest} from "./workspaceRequest";
import type {PlanEntry} from "./WeeklyTasks";
import type {NoteTask} from "./WorkspaceNote";
import {traceId,measureOps,enableOps} from "./operations";
import { cellText } from "./citationDisplay";
import {collectionDrafts} from "./collectionDraft";
import {
  composerDrafts, draftFileIssue, draftFiles, draftMode, draftPreview, encodeDraft, fileScopeIssue, outgoingDraft,
  resolveDraftSkill, unavailableFile, type ComposerDraft, type NeedsReview, type DraftContext,
  type DraftFile, type DraftGap, type DraftSkill,
} from "./composerDraft";
import { composeHint } from "./composeHints";
import { transfer, uploadFiles, type UploadItem } from "./uploadQueue";
import {TurnSessions} from "./turnSessions";
import { readChat, recoveredTurnStatus, readOlder, recentChatPath, onAccountResume } from "./chatSync";
import { downloadFile, downloadBlob, OFFLINE_MODEL, OFFLINE_NOTICE, openingReceipt, postTurn, responseNotice, policyFormatNotice, StreamInterrupted, readReply, recoverTranscript, TemporaryReadFailure } from "./turnStream";
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { createPortal, flushSync } from "react-dom";
import {copyReport} from "./reportClipboard";
import { Brand, ServiceLabel, WelcomeBook, Icon, Modal, Popover, useAction, type LeaveTool } from "./ui";
import { Entry } from "./entry";
import { AccountEntry } from "./AccountEntry";
import { Assessment, reader, readerPath } from "./Assessment";
import { Sidebar, exampleTitle, groupOf, sections, type Change, type Navigation } from "./sidebar";
import {clearFormTab} from "../scripts/form_lab/tabStorage";
import {clearPluginWork} from "./PluginWork";
import {flushPluginWork} from "./pluginAccount";
import {PluginCard} from "./Plugins";
import {sourceUrl} from "./ConnectorSources";
import { StatisticsEvidence, StatisticsSummary, type ConnectorEvidence } from "./StatisticsEvidence";
import { Body, Question, Transcript, warmMarkdown, sourceLocation } from "./messages";
import { useDocuments, useDocumentActions, Documents, SelectionCard } from "./documents";
import {useChatTools} from "./useChatTools";
import { useSkillShortcuts,marketSkill } from "./WritingSkills";
import { explain, memoPayload, type WorkingEdit } from "./onedit";
import { apiFor, hosted, chatModelHint, chatModelLabel, preferredModel, type Model } from "./site";
import { ChatScope, Decisions, workspaceTitle, type Space, type Decision } from "./workspace";
import { SERVICE_NAME, SERVICE_SHORT_NAME } from "./serviceName";
import { DocumentDivider } from "./DocumentDivider";
import { MemoryTransfer, MemoryUse } from "./MemoryTransfer";
import { MEMORY_SECTIONS } from "./memoryImport";
import "./style.css";
import "./documents.css";
import "./navigation.css";

import {QuickStart,SearchRow,SearchScope,searchableChats} from "./ChatDiscovery";
import "./searchScope.css";
import "./workInteractions.css";
import {HomeShortcut} from "./HomeShortcut";
import "./home.css";
import {fitComposerHeight,watchComposerHeight} from "./composerHeight";

import { mergeDocs, notifyLibraryChanged } from "./libraryPages";
import { exclusionNotice, sameDocument } from "./attachmentNotice";
import { FileLibrary, fileStatus, sameFiles } from "./FileLibrary";
import {Coauthor,GuestPage,invitationPanel,type JoinedDocument} from "./Coauthor";
import {useLiveStandby} from "./LiveEditorFrame";
import {proposal,lastCollectionTurn,useCollectionCards,type CollectionEntry} from "./CollectionCard";
import {WorksDesk,useWorksMenu,type WorksDraft} from "./WorksDesk";
import type {Props as CollectionProps} from "./Collections";
import type {RecentDocument} from "./sidebar";
import {request as teamRequest,teamLocation,useInvitationCount} from "./Teams";
import type { Doc, Memory, Ref, Turn, Chat, Example, Demo, Me } from "./chatTypes";
type TrashChat=Chat & {deleted:number;expires:number};

// Keep the collection workflow off the chat and invitation startup path.
function Collections(props:CollectionProps) {
  const [screen,setScreen]=useState<typeof import("./Collections").Collections|null>();
  useEffect(()=>{
    let active=true;
    void import("./Collections").then(module=>{
      if(active)setScreen(()=>module.Collections);
    },()=>{if(active)setScreen(null);});
    return ()=>{active=false;};
  },[]);
  const Screen=screen;
  if(Screen)return <Screen {...props}/>;
  return <Modal title={props.weekly?"주간업무보고":"문서 취합"} close={props.close}>
    <div className="panel-body">{screen===null?<p role="alert">문서 취합 화면을 불러오지 못했습니다. 닫은 뒤 다시 열어 주세요.</p>
      :<p role="status">불러오는 중…</p>}</div>
  </Modal>;
}

function dailyStatus(d: NonNullable<Me["dailyMemory"]>) {
  if (d.pause==="unavailable") return "기억 정리에 사용하던 모델을 지금 이용할 수 없습니다. 접근 권한이 복구되면 다시 확인합니다.";
  if (d.pause==="connection") return "기존 연결이 복구되면 자동으로 정리합니다. 새 연결로 대화를 보내려면 한 번만 확인해 주세요. 확인 전에는 새 연결로 보내지 않습니다.";
  if (d.state==="idle") return "정리할 대화가 없습니다.";
  if (d.state==="ready" && d.slot) return "연결 확인 완료 · 대기 중인 대화를 자동으로 정리합니다.";
  if (!d.slot) return "새 대화부터 정리합니다.";
  const date=new Date(d.slot*1000).toLocaleDateString("ko-KR",{timeZone:"Asia/Seoul",month:"long",day:"numeric"});
  const counts=[d.added && "추가 "+d.added+"건",d.merged && "통합 "+d.merged+"건"].filter(Boolean).join(" · ") || "새로 저장한 기억 없음";
  if (d.state==="done") return date+" · 정리 완료 · "+counts;
  if (d.state==="running") return date+" · 정리 중";
  const previous=d.lastSuccess?" 마지막 완료일 "+new Date(d.lastSuccess*1000).toLocaleDateString("ko-KR",{timeZone:"Asia/Seoul"}):"";
  return date+" · "+(d.state==="changed"?"다음 정리 대기":"정리 중단")+" · 다음 정리 때 남은 대화를 다시 확인합니다."+previous;
}

const memoryKind: Record<Memory["kind"],string> = {
  role:"직무·담당 업무", background:"업무 배경", progress:"진행 상황", preference:"작성 선호",
  method:"작성 방식", work_method:"업무별 작성 방식", fact:"사용자 정보", experience:"업무 경험",
};
function memoryScope(m:Memory,spaces?:Space[]) {
  if (m.imported) return (m.imported.usage==="default"?"기본으로 참고":"관련 질문만")+" · "+
    (m.scope==="global"?"모든 업무":workspaceTitle(spaces,m.scope));
  if (m.scope==="global") return m.matchingWork?"관련 업무만":"전체 업무";
  return m.scope?"업무 · "+workspaceTitle(spaces,m.scope):"저장한 대화만";
}

function notifyLogout(key:"galpi-lock"|"galpi-archive-lock"|"galpi-logout-pending", clear=false){
  try {
    if(clear)localStorage.removeItem(key);
    else localStorage.setItem(key,key==="galpi-lock" ? "logout:"+Date.now() : String(Date.now()));
  } catch { /* Browser storage may be unavailable. Still end the server session. */ }
}

function modelName(provider?: string) {
  if (provider === "openai/gpt-6-luna") return "GPT-6 Luna";
  const model = provider?.split("/")[1] || "";
  if (model === "solar-mini-4-5-261203") return "Solar Mini 4.5";
  if (provider?.includes("inkling-2-small")) return "Inkling 2 Small";
  if (provider?.includes("gemma-4-31b-it")) return "Gemma 4 31B";
  if (provider?.startsWith("local/")) return "로컬 모델";
  return SERVICE_SHORT_NAME;
}

const mobileWidth = window.matchMedia("(max-width: 800px), (max-height: 420px) and (max-width: 1100px)");
const welcomeMessages = [
  "오늘은 어떤 보고서를 작성할까요?",
  "정책 아이디어를 보고서로 구체화할까요?",
  "기존 보고서를 함께 보완해 볼까요?",
  "한글 문서의 내용과 서식을 정비할까요?",
  "동료와 공유할 보고서를 준비할까요?",
  "여러 의견을 모아 보고서를 완성해 볼까요?",
  "업무자료를 한글 보고서로 만들어 볼까요?",
  "여러 부서의 제출자료를 취합해 볼까요?",
];
function initialDark() {
  const preference = localStorage.getItem("galpi-theme");
  return preference ? preference === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches;
}

function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob),
    a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
const weeklyRequest="첨부한 문서 전체를 바탕으로 합친 문서의 첫 쪽에 넣을 요약을 한 쪽으로 작성해 줘.";

function Progress({step,start,background=false}:{step:string;start:number;background?:boolean}) {
  const [seconds, tick] = useState(()=>Math.floor((performance.now()-start)/1000));
  useEffect(()=>{
    const clock=setInterval(()=>tick(Math.floor((performance.now()-start)/1000)),1000);
    return ()=>clearInterval(clock);
  },[start]);
  return <span className="progress"><span role="status">{step}</span>
    {seconds>0 && <span aria-hidden="true"> · {seconds}초</span>}
    {background&&seconds>=15&&step!=="답변 수신 중"&&<span style={{display:"block",marginTop:4}}>
      다른 대화로 이동해도 계속 작성합니다. 완료되면 상단 알림함에서 확인하세요.
    </span>}</span>;
}


type FailedAttachment=DraftGap & {file?:File;error?:string};
const checkingSavedTurn = "저장된 답변을 불러왔습니다. 작업 상태를 확인하고 있습니다.";
const stopUnconfirmed = "중지 여부를 확인하지 못했습니다. 대화를 다시 열어 확인하세요.";

function App({joined:invitationDoc,startForm}:{joined?:JoinedDocument;startForm?:()=>FormStart|undefined}) {
  // A new visit, sign-in or invitation always has its own destination.
  const [reloadTab]=useState(()=>hosted && !reader && !invitationDoc && !location.hash && !location.search &&
    (performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming|undefined)?.type==="reload");
  const resumeId=useRef<string|undefined>(undefined);
  const [recovered,setRecovered]=useState<string>();
  const [demo, setDemo] = useState<Demo | null>(null);
  const [welcomeIndex, setWelcomeIndex] = useState(()=>Math.floor(Math.random()*welcomeMessages.length));
  const canRead = reader && !!(demo?.accountLogin ? demo.archiveOpen : demo?.workspace);
  const catalog = demo?.modelCatalog ?? [];
  const info = (id?: Model | null) => catalog.find(m => m.id === id);
  const [storage, setStorage] = useState<Model>("");
  const [model, setModel] = useState<Model>("");
  const [pricePause,setPricePause]=useState<{id:Model}>();
  useEffect(()=>{
    if(!pricePause)return;
    const timer=setTimeout(()=>setPricePause(undefined),60000);
    return ()=>clearTimeout(timer);
  },[pricePause]);
  const modelOption=(id:Model)=>chatModelLabel(info(id))+(pricePause?.id===id?" · 단가 확인 중":"");
  const offline=model===OFFLINE_MODEL;
  const internal=model.startsWith("internal_");
  const apiRoot = apiFor(storage);
  // Reading a transcript changes only its composer, never the next blank chat.
  const lastChoice=useRef<Model>("");
  function blankModel(context?:DraftContext) {
    return info(context?.model)?.id ?? info(lastChoice.current)?.id ?? storage;
  }
  function choose(next: Model,explicit=false) {
    const selected = info(next);
    if (!selected) return;
    setModel(next);
    if(explicit){
      lastChoice.current=next;
      sessionStorage.setItem("galpi-model", next);
    }
    if (!selected.web) W(false);
  }
  const [gate, setGate] = useState(false);
  const [signingIn, setSigningIn] = useState(false);
  const [dark, setDark] = useState(initialDark);
  const [mobile, setMobile] = useState(mobileWidth.matches);
  const [collapsed, setCollapsed] = useState(false);
  const [showDown, setShowDown] = useState(false);
  const [transfers, setTransfers] = useState<UploadItem[]>([]);
  const [failedFiles, setFailedFiles] = useState<FailedAttachment[]>([]);
  const uploading = transfers.length > 0;
  const [example, setExample] = useState<Example | null>(null);
  const [archiveItems, setArchiveItems] = useState<Example[] | null>(null);
  const [archiveError, setArchiveError] = useState("");
  const [archiveBusy, setArchiveBusy] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [copied, setCopied] = useState<{id:string;report:boolean} | null>(null);
  const [token, key] = useState(hosted ? "" : sessionStorage.getItem("chatnext") || ""),
    [me, setMe] = useState<Me | null>(null);
  const [noticeBusy,setNoticeBusy]=useState(false);
  const common = !!me?.commonModels?.includes(storage);
  const daily = me?.dailyMemory;
  const threadOnly = hosted && model !== storage && !(common && me?.commonModels?.includes(model));
  const [list, setList] = useState<Chat[]>([]),
    [chat, setChat] = useState<Chat | null>(null),
    [query, Q] = useState("");
  const [restoredFiles,setRestoredFiles]=useState<DraftFile[]>([]);
  const [checkingFiles,setCheckingFiles]=useState(false);
  const [lookupRetry,retryLookup]=useState(0);
  const [searchFilter,filterSearch]=useState<string|null>(null);
  const [lostSkill,setLostSkill]=useState(false);
  const [needsReview,setNeedsReview]=useState<NeedsReview>();
  const [storageFailed,setStorageFailed]=useState(false);
  function stashDraft() {
    if (!directChat || chat?.studio) return;
    draftStore.stash(bundleChat,outgoingDraft(input,draftContext,correction,!!acceptedChat && !regenerating));
  }
  const [shortcuts,showShortcuts]=useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [trashOpen,setTrashOpen]=useState(false);
  const [trashRows,setTrashRows]=useState<TrashChat[]>([]);
  const [trashBusy,setTrashBusy]=useState(false);
  const [trashError,setTrashError]=useState("");
  const [loadingOlder,setLoadingOlder]=useState(false);
  const olderRequest=useRef<string|undefined>(undefined);
  const prependAnchor=useRef<{chat:string;turn:string;top:number}|undefined>(undefined);
  const [adding, addMenu] = useState<HTMLElement|null>(null);
  const [navigation, setNavigation] = useState<Navigation>({version:0,projects:[],manual:[]});
  const [listState, setListState] = useState<"loading"|"ready"|"failed">(hosted?"loading":"ready");
  const filters=React.useMemo<{current:import("./FileLibrary").LibraryFilters}>(()=>({current:{query:"",latest:false,space:undefined as string|null|undefined}}),[storage,token,demo?.workspace]);
  const [libraryState, setLibraryState] = useState<"loading"|"ready"|"failed">(hosted?"loading":"ready");
  const [newProject, setNewProject] = useState<string>();
  const sidebarVersion=useRef(0);
  const sidebarEpoch=useRef(0);
  const sidebarPages=useRef(1);
  const paging=useRef(false);
  async function moreChats(){
    if(paging.current || sidebarMutation.current || !navigation.more?.length)return;
    paging.current=true;
    setSidebarError("");
    try {await readList(undefined,true);}
    catch {setSidebarError("다음 대화를 불러오지 못했습니다. 다시 시도해 주세요.");}
    finally {paging.current=false;}
  }
  const sidebarMutation=useRef<Promise<Chat[]> | null>(null);
  const [sidebarBusy,setSidebarBusy]=useState(false);
  const [sidebarError,setSidebarError]=useState("");
  const libraryEpoch=useRef(0);
  const [libraryRevision,refreshPages]=useState(0);
  const [searchRetry, retrySearch] = useState(0);
  const [searchFailed, setSearchFailed] = useState(false);
  const [jump,setJump]=useState<{chat:string;turn:string;question:boolean;extra?:Turn}>();
  const [found, setFound] = useState<Chat[] | null>(null);
  const [docs, setDocs] = useState<Doc[]>([]),
    [mem, setMem] = useState<(Memory|Decision)[]>([]),
    [selected, select] = useState<string[]>([]);
  const filesById = React.useMemo(() => new Map(docs.map(d => [d.id, d])), [docs]);
  const [input, I] = useState(""),
    [approve, A] = useState(false),
    [history, H] = useState(false),
    [web, W] = useState(false),
    [correction, C] = useState(false);
  const [searchChoice,setSearchChoice]=useState<{owner:Demo["workspace"];id:string;model:Model;mode:DraftContext["searchMode"]}>();
  const directChat = demo?.enabled === false && me?.direct_chat === true;
  const draftStore=useMemo(()=>composerDrafts(hosted && directChat ? demo?.workspace : null),[directChat,demo?.workspace,token]);
  const restoring=useRef(0);
  useLayoutEffect(()=>()=>{restoring.current++;},[demo?.workspace,token]);
  const sessions=useMemo(()=>new TurnSessions(),[demo?.workspace,token]);
  useLayoutEffect(()=>()=>sessions.clear(),[sessions]);
  const regenerating=!!sessions.current?.retry;
  const receipt=useMemo(()=>openingReceipt(draftStore),[draftStore]);
  const [startedAt,setStartedAt]=useState(0);
  const [streaming,setStreaming]=useState(false);
  const [acceptedChat,setAcceptedChat]=useState<string>();
  const approvedForSend = !offline && (demo?.enabled || directChat || approve);
  const [scopeSaving,setScopeSaving]=useState(false);
  const [navigating, NV] = useState(false);
  const [practice, showPractice] = useState<string>();
  const startPractice = () => {setMobileOpen(false);showPractice(demo?.workspace??undefined);};
  const [settings, showSettings] = useState<"library" | "memories" | null>(null);
  const [openingInvite,setOpeningInvite]=useState(!!invitationDoc);
  const [coauthor,showCoauthor]=useState<boolean|"new">(false);
  const collectionDraft=useMemo(()=>({file:collectionDrafts(demo?.workspace),mail:collectionDrafts()}),[demo?.workspace]);
  const [collections,showCollections]=useState<boolean|"weekly"|CollectionEntry|{resume:PlanEntry}>(false);
  const [planLibrary,fromPlan]=useState<PlanEntry["level"]>();
  const [teamView,setTeamView]=useState<boolean|Doc>(false);
  const [sharedVersion, setSharedVersion] = useState(()=>hosted ? teamLocation() : undefined);
  const [dropping, setDropping] = useState(false);
  const [busy, B] = useState(false),
    [live, L] = useState(""),
    [pending, P] = useState(""),
    [progress, G] = useState(""),
    [rid, R] = useState(""),
    [chatError, editorIssue] = useState(""),
    [libraryError, libraryIssue] = useState(""),
    [memoryError, memoryIssue] = useState("");
  // Async callbacks keep the setter for their originating surface.
  const [error,E]=settings==="library" ? [libraryError,libraryIssue] as const :
    settings==="memories" ? [memoryError,memoryIssue] as const : [chatError,editorIssue] as const;
  useEffect(()=>{ E(""); },[E]);
  const [memoryBody,MB]=useState("");
  const [memoryQuery,filterMemory]=useState("");
  const [memoryType,classifyMemory]=useState("");
  const [importingMemory,showMemoryImport]=useState(false);
  const [importsOnly,showImportsOnly]=useState(false);
  const importedMemories=useMemo(()=>mem.filter((m):m is Memory=>m.kind!=="decision"&&!!m.imported),[mem]);
  const importLabels=useMemo(()=>new Map(importedMemories.filter(m=>m.active&&m.confirmed)
    .map(m=>[m.id,m.imported!.source+" · "+MEMORY_SECTIONS[m.imported!.section-1]])),[importedMemories]);
  const [importNotice,reportImport]=useState("");
  const [rewrite,setRewrite]=useState<{id:string;text:string;context:DraftContext}>();
  useEffect(()=>setRewrite(undefined),[chat?.id]);
  const [editingMemory,setEditingMemory]=useState<Memory|"new"|null>(null);
  const materialNotice=demo?.enabled?"공개 체험에서는 가상 자료만 사용하세요.":
    !demo?.closedAttachmentsApproved?"온AI 베타 인터넷 시범 환경에서는 가상 자료만 사용하세요.":
    `${SERVICE_NAME} 베타는 행정망 서비스입니다. 민감(S)·공개(O) 등급의 업무자료를 첨부할 수 있습니다.`;
  const [evidence, setEvidence] = useState("");
  const [connectorEvidence,setConnectorEvidence] = useState<ConnectorEvidence>();
  const [origin, setOrigin] = useState<string>();
  const [slides,setSlides]=useState<Ref["slides"]>();
  const [scanImage,setScanImage]=useState("");
  const [scanLocation,setScanLocation]=useState("");
  const evidenceId=useRef(0);
  const [markdownView,setMarkdownView]=useState(false);
  type ReviewEvidence=Pick<Ref,"reviewComments"|"reviewUnknown">;
  const [reviewEvidence,setReviewEvidence]=useState<ReviewEvidence>();
  const [referencePage,setReferencePage]=useState<{turn:string;number:number;start:number;total:number;count:number;range:string}>();
  const [retrySource,setRetrySource]=useState<{turn:string;number:number;start:number}>();
  const [readingSource,setReadingSource]=useState(false);
  function EV(body:string, source?:string, location="",pictures?:Ref["slides"],markdown=false,connector?:ConnectorEvidence,review?:ReviewEvidence){
    setReferencePage(undefined);setRetrySource(undefined);setReadingSource(false);
    setReviewEvidence(review);
    setConnectorEvidence(connector);setMarkdownView(markdown);evidenceId.current++;setSlides(pictures);setScanImage("");setScanLocation(location);setEvidence(body);setOrigin(source);
  }
  function returnToSource(tid:string){
    void navigate(async()=>{
      const row=await req("/turns/"+tid+"/origin");
      let current=chat;
      if(row.id!==chat?.id){
        if((input.trim()||selected.length) && !confirm("입력 중인 내용을 닫고 원래 대화로 이동할까요?"))return;
        if(!await work.leaveChat())return;
        stashDraft();
        current=await load(row.id);
      }
      if(!current?.turns.some(t=>t.id===tid))setChat(await req("/chats/"+row.id));
      stick.current=false;
      showSettings(null); EV("");
      requestAnimationFrame(()=>document.getElementById(tid)?.scrollIntoView({block:"center"}));
    });
  }
  const noteTask=useRef<(NoteTask & {space:string})|undefined>(undefined);
  const [noteReview,setNoteReview]=useState<{turn:string;revision:string}>();
  const [workspace, setWorkspace] = useState("");
  function cancelMemoryEdit(){
    if(!editingMemory||blocked)return;
    const trigger="memory-"+(editingMemory==="new"?"new":editingMemory.id);
    resetMemory();
    requestAnimationFrame(()=>document.getElementById(trigger)?.focus());
  }
  function resetMemory(){setEditingMemory(null);MB("");showMemoryImport(false);reportImport("");}
  const stick = useRef(true);
  const sidebarButton = useRef<HTMLButtonElement>(null);
  const spaceDrop=useRef<import("./FileLibrary").SpaceDrop>(null);
  const [libraryHeader,setLibraryHeader]=useState<HTMLDivElement|null>(null);
  const [hubMode,setHubMode]=useState<"recent"|"spaces"|"space">("recent");
  const [hubKey,reopenHub]=useState(0);
  const [hubSpace,setHubSpace]=useState("");
  const [picking,setPicking]=useState(false);
  const [hint,setHint]=useState<{kind:ReturnType<typeof composeHint>; text:string; chat?:string}>();
  const filePicker = useRef<HTMLInputElement>(null);
  const inputEl = useRef<HTMLTextAreaElement>(null),
    transcript = useRef<HTMLElement>(null);
  const connectComposer=React.useCallback((field:HTMLTextAreaElement|null)=>{
    inputEl.current=field;
    if(!field)return;
    const disconnect=watchComposerHeight(field);
    return ()=>{disconnect();inputEl.current=null;};
  },[]);
  const attachButton=useRef<HTMLButtonElement>(null);
  const uploadList=useRef<HTMLDivElement>(null);
  const [focusComposer, requestComposerFocus] = useState(false);
  const auth = React.useMemo((): Record<string,string> => {
    if (hosted && demo?.workspace) return {"X-Galpi-Workspace":demo.workspace};
    if (token && demo && !demo.enabled) return {Authorization:"Bearer " + token};
    return {};
  }, [demo, token]);
  const editorAuth = React.useMemo(()=>({apiRoot, headers:auth,memoAuthor:demo?.name}), [apiRoot, auth,demo?.name]);
  const showExample = (item: Example | null) => {
    setExample(item);
    EV("");
    setMobileOpen(false);
    if(reader){
      if(item && location.hash!=="#example="+encodeURIComponent(item.id))window.history.pushState(null,"",readerPath(item));
      if(!item)window.history.replaceState(null,"",location.pathname);
    } else if (demo?.archive || demo?.enabled) {
      window.history.replaceState(null, "", item ? "#example=" + item.id : window.location.pathname);
    }
  };
  const req = React.useCallback(
    (path: string, method = "GET", body?: unknown, home = storage, signal?:AbortSignal) =>
      workspaceRequest(apiFor(home), auth, hosted, demo?.enabled, path, method, body, signal),
    [storage, demo?.enabled, auth],
  );
  const act = async (fn: () => Promise<unknown>) => {
    E("");
    try {
      await fn();
    } catch (e) {
      E(String(e));
    }
  };
  const navigate = async (fn: () => Promise<unknown>) => {
    NV(true);
    try {
      await act(fn);
    } finally {
      NV(false);
    }
  };
  const saveLink = (path:string, method:string, body?:unknown) => {
    void navigate(async () => {
      await req(path,method,body);
      if(chat && path==="/chats/"+chat.id+"/workspace")setChat(await req(recentChatPath(chat.id)));
      await refresh();
    });
  };
  const chats = async (suffix = ""): Promise<Chat[]> => {
    const path = "/chats" + suffix;
    if (!hosted) return req(path);
    // Each list is read under the same authenticated browser. Do not move or
    // duplicate chats, files or editor sessions to change the answering model.
    const groups = await Promise.all([storage, ...catalog.map(m => m.id).filter(id => id !== storage && !(common && me?.commonModels?.includes(id)))]
      .map(async home => {
        const rows: Chat[] = await req(path, "GET", undefined, home);
        return rows.map(row => ({ ...row, storage: home }));
      }));
    return groups.flat().sort((a,b) => (b.updated ?? 0) - (a.updated ?? 0));
  };
  async function syncList(change?:Change) {
    if(sidebarMutation.current) await sidebarMutation.current.catch(()=>undefined);
    return readList(change);
  }
  async function readList(change?:Change, next=false) {
    if(!hosted) {
      const rows=await chats();
      setList(rows);
      return rows;
    }
    const request=++sidebarEpoch.current;
    const pages=sidebarPages.current+(next?1:0);
    const response=await fetch("/work/sidebar", {method:change?"POST":"GET", cache:"no-store",
      headers:{...auth,"Content-Type":"application/json","X-Sidebar-Pages":String(pages),
        ...(chat?.id && !chat.studio?{"X-Sidebar-Focus":chat.id}:{}),
        ...(next && navigation.cursor?{"X-Sidebar-Cursor":navigation.cursor}:{})},
      body:change?JSON.stringify({...change,version:sidebarVersion.current}):undefined});
    if(change && (response.status===409 || response.status===404)){
      const reason=(await response.json().catch(()=>null))?.detail;
      await readList();
      if(reason==="workspace_name_exists")throw Error("이미 있는 업무공간 이름입니다.");
      if(change.action==="deleteProject")throw Error("연결된 자료나 하위 공간, 공유 상태를 업무공간에서 확인하세요.");
      throw Error("목록이 변경되어 다시 불러왔습니다. 항목을 확인한 뒤 다시 시도하세요.");
    }
    if(!response.ok)throw Error(response.status===401?"다시 로그인해 주세요.":"대화 목록을 가져오거나 변경할 수 없습니다.");
    const {chats:batch,focused,append,...data}:Navigation & {chats:Chat[];focused?:Chat;append?:boolean}=await response.json();
    const rows=append?[...list,...batch]:batch;
    if(request===sidebarEpoch.current){
      sidebarPages.current=pages;
      sidebarVersion.current=data.version;
      setNavigation(data);
      // The first sidebar read can upgrade folders after /me has already loaded.
      if(data.projects.some(f=>f.space)){
        setMe(old=>{
          if(!old?.workspaces)return old;
          const known=new Map(old.workspaces.map(s=>[s.name,s]));
          const missing=data.projects.filter(f=>f.space&&!known.has(f.space));
          if(!missing.length)return old;
          return {...old,workspaces:[...missing.map(f=>({name:f.space!,title:f.title,discoverable:false,
            parent:data.projects.find(parent=>parent.id===f.parent)?.space})),...old.workspaces]};
        });
      }
      setListState("ready");
      setList(rows);
      setChat(old=>{
        const item=old&&rows.find(r=>r.id===old.id);
        return old&&item&&old.title!==item.title ? {...old,title:item.title}:old;
      });
      setNewProject(id=>data.projects.some(p=>p.id===id)?id:undefined);
    }
    return focused?[...rows,focused]:rows;
  }
  async function changeSidebar(change:Change) {
    if(sidebarMutation.current) return;
    setSidebarError("");
    setSidebarBusy(true);
    const request=readList(change);
    sidebarMutation.current=request;
    try {
      await request;
      if(common&&["addProject","renameProject","moveProject","deleteProject"].includes(change.action)){
        const spaces=await req("/workspaces");
        setMe(old=>old&&{...old,workspaces:spaces});
        notifyLibraryChanged();
      }
    } catch(e) {
      setSidebarError(e instanceof Error ? e.message : String(e));
    } finally {
      sidebarMutation.current=null;
      setSidebarBusy(false);
    }
  }
  function fetchList(){
    setListState("loading");
    const read=syncList();
    const request=sidebarEpoch.current;
    read.catch(()=>{if(request===sidebarEpoch.current)setListState("failed");});
  }
  function remember(files:Doc[]){
    if(files.length)setDocs(old=>mergeDocs(old,files));
  }
  function lookup(ids:string[],home=storage):Promise<Doc[]> {
    return ids.length ? req("/account/library/lookup","POST",{ids},home) : Promise.resolve([]);
  }
  const activeIds=useRef<string[]>([]);
  async function currentFileUpdate(home=storage){
    const ids=activeIds.current;
    const scoped=me?.commonModels?.includes(home);
    const files:Doc[]=scoped?await lookup(ids,home):await req("/files","GET",undefined,home);
    // The caller may wait on unrelated requests before committing this snapshot.
    // A newer selection (including a retry) owns the catalog in that case.
    return (old:Doc[])=>scoped&&ids!==activeIds.current || sameFiles(old,files)?old:files;
  }
  async function fetchLibrary(account=common) {
    const epoch = ++libraryEpoch.current;
    setLibraryState("loading");
    try {
      const [files, memories] = await Promise.all([account?null:req("/files"), req("/memories")]);
      if (epoch !== libraryEpoch.current) return;
      // The account lookup effect owns the hydrated attachment list. Startup
      // can finish after it and must not replace exact editions with an empty list.
      if(files)setDocs(current => sameFiles(current, files) ? current : files);
      if (memories) setMem(memories);
      setLibraryState("ready");
    } catch {
      if (epoch === libraryEpoch.current) setLibraryState("failed");
    }
  }
  async function createChat(){
    const c=await req("/chats","POST");
    if(hosted&&newProject) {
      try {
        await syncList({action:"move",id:c.id,to:newProject});
        setNewProject(undefined);
      } catch {
        E("업무공간에 넣지 못해 최근에 대화를 만들었습니다. 대화 메뉴에서 옮길 수 있습니다.");
      }
    }
    return c;
  }
  const refresh = async (home = storage) => {
    const [user, files, memories] = await Promise.all([
      req("/me", "GET", undefined, home),
      currentFileUpdate(home),
      req("/memories", "GET", undefined, home),
    ]);
    libraryEpoch.current++;
    setLibraryState("ready");
    if (home !== storage) { H(false); resetMemory(); }
    else if (!hosted && !me && user.direct_chat) H(!!user.personalize);
    setStorage(home);
    setMe(user);
    setDocs(files);
    refreshPages(n=>n+1);
    setMem(memories);
  };
  function openSettings(page: "library" | "memories",invites=false,pick=false) {
    if(settings!=="library"||page!=="library"||invites||pick)fromPlan(undefined);
    setPicking(pick);
    if(page==="library"&&invites){setHubMode("recent");setHubSpace("");reopenHub(n=>n+1);}
    if(page==="library"&&!pick&&!mobile)setCollapsed(false);
    setTeamView(invites);
    setSharedVersion(undefined);
    if (mobile) setMobileOpen(false);
    showSettings(page);

    // Another device or the overnight job can change memories between sends.
    if (page==="memories" && common) void navigate(async()=>{
      const [user,memories]=await Promise.all([req("/me"),req("/memories")]);
      setMe(user);
      setMem(memories);
    });
  }
  const load = async (id: string, home = storage, expected?: string, keepComposer=false) => {
    warmMarkdown();
    // Account models share a file catalog. Switching between their conversations
    // needs only the transcript, not another copy of every document and memory.
    const readHome=common&&me?.commonModels?.includes(home)?storage:home;
    const got = await readChat(path=>req(path, "GET", undefined, readHome), id,
      readHome===storage ? chat ?? undefined : undefined, expected);
    setNewProject(undefined);
    if (readHome !== storage) await refresh(readHome);
    const mode=draftMode(directChat,!!got.studio,!!expected,keepComposer);
    const historyModel=info(got.turns.at(-1)?.model)?.id ?? home;
    if(mode==="restore"){
      await restoreComposer(id,draftStore.restore(id),readHome,historyModel);
    }else if(hosted)choose(historyModel);
    if(got.studio){
      // Old tabs can still have this run in cached sidebar pages or search results.
      setList(rows=>rows.filter(row=>row.id!==id));
      setFound(rows=>rows?.filter(row=>row.id!==id)??null);
    }
    const active=expected ? undefined : sessions.rejoin(got);
    if(active){
      stick.current=true;
      B(true); setStreaming(true); setAcceptedChat(got.id);
      setStartedAt(active.startedAt);
      P(active.question); R(active.turn!); G(active.step); L(active.answer);
    }
    setChat(got);
    showExample(null);
    setMobileOpen(false);
    if (mode==="clear" || mode==="submitted") {
      if(mode==="clear"){
        work.restoreWriting(undefined);
        I("");
      }
      setWorkspace("");
      select([]);
      setRestoredFiles([]);
      setFailedFiles([]);
      setLostSkill(false);setNeedsReview(undefined);
      C(false);
      W(false);
      A(false);
    }
    EV("");
    return got;
  };
  const fresh = async () => {
    const c = await req("/chats", "POST");
    await load(c.id);
    await syncList();
    Q("");
    return c.id;
  };
  const initialProfile=useRef<{session:Demo;model:Model;profile:Me}|null>(null);
  async function configure(signal?:AbortSignal) {
    const url=hosted ? (reader?"/work/session":"/work/session?startup=1") : "/api/demo";
    const cfg=await fetch(url,{signal,cache:"no-store"});
    if(!cfg.ok)throw Error(SERVICE_NAME+"에 연결할 수 없습니다.");
    type Startup={profile:Omit<Me,"provider">;models:Partial<Record<Model,Pick<Me,"provider">>>};
    const {startup,...config}:Demo & {startup?:Startup}=await cfg.json();
    initialProfile.current=null;
    if(hosted){
      sessionStorage.removeItem("galpi-text-only");
      config.enabled=false;
      if(!config.workspace&&teamLocation())window.history.replaceState(null,"","#login");
      if(config.workspace && !reader){
        const preferred=preferredModel(config.modelCatalog);
        const resume=reloadTab && signal && !sharedVersion
          ? composerDrafts(config.workspace).resume(config.modelCatalog!.map(m=>m.id)) : undefined;
        resumeId.current=resume?.id;
        const initial=resume?.home ?? preferred;
        const binding=startup?.models[initial];
        if(startup && binding)initialProfile.current={session:config,model:initial,profile:{...startup.profile,...binding}};
        setStorage(initial);
        lastChoice.current=preferred;
        setModel(preferred);
      }
      setGate(reader && config.accountLogin ? !config.archiveOpen : !config.workspace);
    } else if(config.enabled || config.archive) {
      let items=config.examples;
      if(config.archive){
        const r=await fetch("/api/demo/archive",{cache:"no-store",signal});
        if(r.ok){items=await r.json();setArchiveItems(items);}
        else {
          setGate(true);
          if(r.status!==401)setArchiveError("보관함에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요.");
        }
      }
      setExample(items.find(item=>location.hash==="#example="+item.id)??null);
    }
    setDemo(config);
    return config;
  }
  useEffect(()=>{
    const controller=new AbortController();
    configure(controller.signal).catch(e=>{if(!controller.signal.aborted)E(String(e));});
    return ()=>controller.abort();
  },[]);
  useEffect(()=>{
    if(!canRead)return;
    const ctrl=new AbortController();
    fetch("/api/demo/archive",{signal:ctrl.signal,cache:"no-store"}).then(async r=>{
      if(!r.ok)throw Error();
      const items:Example[]=await r.json();
      setArchiveItems(items);
      const item=items.find(t=>location.hash==="#example="+encodeURIComponent(t.id));
      if(item){
        window.history.replaceState(null,"",readerPath(item));
        setExample(item);
      }
    }).catch(()=>{if(!ctrl.signal.aborted)setArchiveError("평가 대화를 불러오지 못했습니다. 접속 상태를 확인하세요.");});
    return ()=>ctrl.abort();
  },[canRead]);
  useEffect(()=>{
    if(!reader||!archiveItems)return;
    const back=()=>setExample(archiveItems.find(t=>location.hash==="#example="+encodeURIComponent(t.id))??null);
    window.addEventListener("popstate",back);
    return ()=>window.removeEventListener("popstate",back);
  },[archiveItems]);

  async function unlockArchive(code: string) {
    setArchiveError("");
    setArchiveBusy(true);
    try {
      const r = await fetch("/api/demo/archive/unlock", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({code}),
      });
      if (r.status === 401) {
        setArchiveError(hosted && !reader ? "접속 코드를 확인해 주세요." : "열람 코드를 확인해 주세요.");
        return;
      }
      if (!r.ok) throw Error();
      if (hosted) {
        const state=await configure();
        if(!(reader && state.accountLogin ? state.archiveOpen : state.workspace))throw Error();
        return;
      }
      const items: Example[] = await req("/demo/archive");
      setArchiveItems(items);
      sessionStorage.removeItem("galpi-text-only");
      setGate(false);
      showExample(items.find(item => location.hash === "#example=" + item.id) ?? null);
    } catch {
      setArchiveError("대화 목록을 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.");
    } finally {
      setArchiveBusy(false);
    }
  }
  function returnToEntry() {
    sessionStorage.removeItem("galpi-text-only");
    if (hosted && (demo?.workspace || reader)) { location.reload(); return; }
    setArchiveItems(null);
    showExample(null);
    setArchiveError("");
    setGate(true);
    Q("");
  }
  const session = hosted ? demo?.workspace : token;
  const [signingOut,setSigningOut]=useState(false);
  const activeChat=acceptedChat ?? chat?.id;
  useLayoutEffect(()=>{
    if(!directChat || signingOut)return;
    draftStore.remember(example || chat?.studio ? undefined : activeChat,storage);
  },[directChat,signingOut,draftStore,example,chat?.studio,activeChat,storage]);
  useEffect(()=>{
    if(recovered===undefined)return;
    if(recovered!==(activeChat??"") || !input){setRecovered(undefined);return;}
    const timer=window.setTimeout(()=>setRecovered(undefined),5000);
    return ()=>window.clearTimeout(timer);
  },[recovered,activeChat,input]);
  const [otherTabLeaving,setOtherTabLeaving]=useState(false);
  useLayoutEffect(()=>{
    enableOps(!!demo?.diagnostics && !signingOut && !otherTabLeaving);
  },[demo?.diagnostics,signingOut,otherTabLeaving]);
  useEffect(() => {
    if (!hosted) return;
    let resumeTimer:number|undefined;
    const resume = (e: PageTransitionEvent) => { if(e.persisted) location.reload(); };
    const locked = (e: StorageEvent) => {
      if(e.key==="galpi-logout-pending" && demo?.workspace){
        // Stop only speculative loads. Keep real documents intact until
        // the existing successful logout notification arrives.
        window.clearTimeout(resumeTimer);
        setOtherTabLeaving(!!e.newValue);
        if(e.newValue)resumeTimer=window.setTimeout(()=>setOtherTabLeaving(false),15000);
      }
      if(e.key==="galpi-lock" && e.newValue?.startsWith("logout:")){
        clearPluginWork();
        clearFormTab(demo?.workspace);
        composerDrafts(demo?.workspace).clear();
      }
      if ((e.key === "galpi-lock" && (demo?.workspace || canRead)) ||
          (e.key === "galpi-archive-lock" && canRead)) location.reload();
    };
    window.addEventListener("pageshow",resume);
    window.addEventListener("storage",locked);
    return () => {
      window.clearTimeout(resumeTimer);
      window.removeEventListener("pageshow",resume);
      window.removeEventListener("storage",locked);
    };
  }, [demo?.workspace,canRead]);
  useEffect(() => {
    if (!demo || gate || me || reader || (!demo.enabled && !session)) return;
    const login = async () => {
      if (hosted) {
        // A new visit opens an empty composer. Don't let late list or library
        // responses clear a draft, replace an uploaded file or change providers.
        // Only consume the profile from this exact login once. Other models,
        // older servers and subsequent refreshes still go through /me.
        const first=initialProfile.current;
        initialProfile.current=null;
        const user:Me=first?.session===demo && first.model===storage ? first.profile : await req("/me");
        if(sharedVersion){setTeamView(true);showSettings("library");}
        if(sharedVersion||["#new","#login","#signup","#home","#features"].includes(location.hash))
          window.history.replaceState(null,"",location.pathname + location.search);
        if(user.direct_chat) {
          const id=resumeId.current;
          resumeId.current=undefined;
          let current="";
          let historyModel:Model|undefined;
          if(id){
            // Recheck ownership and read the current head before exposing a draft.
            // Reload only restores a draft. Never send it or reconnect an editor.
            try {
              const saved:Chat=await req(recentChatPath(id),"GET",undefined,storage,AbortSignal.timeout(8000));
              if(saved.id!==id || saved.studio)throw Error();
              current=id;
              historyModel=saved.turns.at(-1)?.model ?? undefined;
              setChat(saved);
            } catch {
              E("이전 대화를 열 수 없습니다. 대화 목록에서 다시 확인해 주세요.");
            }
          }
          const store=composerDrafts(demo.workspace);
          const draft=store.restore(current);
          await restoreComposer(current,draft,storage,info(historyModel)?.id ?? (current?storage:blankModel()),!!user.onedit);
          if(draft.text)setRecovered(current);
        }
        setMe(user);
        fetchList();
        fetchLibrary(!!user.commonModels?.includes(storage));
        return;
      }
      if (demo.enabled) await req("/demo/session", "POST");
      await refresh();
      if (!demo.enabled) sessionStorage.setItem("chatnext", token);
      const rows = await syncList();
      if (rows.length && !demo.enabled && !example) await load(rows[0].id, rows[0].storage);
    };
    setSigningIn(true);
    login().catch(e => {
      if (!demo.enabled) {
        setMe(null);
        if (hosted) { setArchiveItems(null); setExample(null); setDemo({...demo,workspace:null}); setGate(true); setArchiveError("다시 접속해 주세요."); }
        else sessionStorage.removeItem("chatnext");
        key("");
      }
      E(String(e));
    }).finally(() => setSigningIn(false));
  }, [token, demo, gate]);
  useEffect(() => {
    setSearchFailed(false);
    if (!me || !query.trim()) {
      filterSearch(null);
      setFound(null);
      return;
    }
    setFound(null);
    let valid = true;
    const timer = window.setTimeout(() => {
      chats("?q=" + encodeURIComponent(query.trim().normalize("NFC")))
        .then(rows => { if (valid) setFound(rows); })
        .catch(() => { if (valid) setSearchFailed(true); });
    }, 160);
    return () => { valid = false; window.clearTimeout(timer); };
  }, [query, !!me, list, searchRetry]);

  const visible = example || chat;
  const studio = !example && !!chat?.studio;
  const chatScope = chat?.turns.at(-1)?.workspace;
  const sourceSpace = chat?.head ? chatScope ?? "" : workspace.trim();
  const canConsult = hosted && common && !threadOnly && !!demo?.accountLogin && !!demo.workspace &&
    !studio && !example && !web && !correction;
  // A skill can refer to editions that were never attached to this chat.
  // Reopen the full picker after an account refresh replaces the hot set.
  const writingRead=useRef(0);
  const loadWritingLibrary=React.useCallback(async()=>{
    if(!common || !session || gate)return;
    const read=++writingRead.current;
    const rows=await req("/files");
    if(read===writingRead.current)remember(rows);
  },[common,session,gate,req,libraryRevision]);
  useEffect(()=>()=>{writingRead.current++;},[loadWritingLibrary]);
  function permitWriting(id:string,enabled:boolean) {
    if(!common)return permit(id,enabled);
    return navigate(async()=>{
      const read=writingRead.current;
      await work.changeFileAccess(()=>req("/files/"+id+"/permission","PUT",{enabled}));
      notifyLibraryChanged();
      const rows=await lookup([id]);
      if(read===writingRead.current)setDocs(old=>mergeDocs(old.filter(d=>d.id!==id),rows));
    });
  }
  const writingSources = React.useMemo(()=>({
    library:docs.filter(d=>d.workspace!==null && ["extracted","partial"].includes(d.status)),
    saved:docs.filter(d=>/-작성스킬\.md$/i.test(d.name) && (d.approved || d.pending) &&
      d.workspace!==null && (!d.workspace || d.workspace===(chatScope||workspace).trim().toLowerCase())),
    originals:docs.filter(d=>/\.hwpx$/i.test(d.name) && ["extracted","partial","empty"].includes(d.status)
      && (d.workspace==="" || d.workspace===(chatScope ?? workspace).trim().toLowerCase())),
  }),[docs,chatScope,workspace]);
  const weekly=React.useMemo(()=>({summaryIds:undefined as string[]|undefined,current:undefined as import("./WritingSkills").WeeklySession|undefined}),
    [chat?.id,storage,workspace,chatScope,token,demo?.workspace]);
  const selectedFiles=selected.flatMap(id=>filesById.get(id) ?? []);
  const answerForms=selectedFiles.filter(f=>!f.archived&&/\.hwpx?$/i.test(f.name));
  const attachedForms=answerForms.filter(f=>/\.hwpx$/i.test(f.name));
  const comparing=selectedFiles.length>1 && selectedFiles.length===selected.length &&
    !!selectedFiles[0].newest && selectedFiles.every(f=>f.newest===selectedFiles[0].newest);
  const [openingFile,setOpeningFile]=useState<Doc>();
  const [personalCopy,askPersonalCopy]=useState<Doc>();
  useEffect(()=>{if(settings!=="library")askPersonalCopy(undefined);},[settings]);
  const libraryActive=useRef(false);
  libraryActive.current=settings==="library";
  async function openLibraryFile(doc:Doc){
    if(openingFile||blocked||web)return;
    askPersonalCopy(undefined);
    libraryIssue("");
    setOpeningFile(doc);
    try {
      await work.openWorkspace({id:doc.id,name:doc.name,openDirect:true},undefined,doc.workspace??undefined);
    } finally {setOpeningFile(undefined);}
  }
  // Only the fresh document conversation borrows a workspace. A folded
  // editor still owns its link, but a sent conversation owns its own scope.
  const borrowed=useRef<{id:string;before:string;space:string}|null>(null);
  const priorScope=useAction(()=>chat?.head ? "" : workspace);
  const releaseScope=useAction(()=>{
    const active=borrowed.current;
    borrowed.current=null;
    if(active && chat?.id===active.id && !chat.head)
      setWorkspace(value=>value===active.space ? active.before : value);
  });
  const work:ReturnType<typeof useDocuments>=useDocuments({
    releaseScope,
    restoreScope:value=>{borrowed.current=null;setWorkspace(value);},
    createFolder:(title,parent)=>manageWorkspace("/workspaces","POST",{title,parent}) as Promise<Space>,
    leftTeam:link=>{openSettings("library",true);setSharedVersion(link);},
    spaces:me?.workspaces,
    saveSpace:navigation.projects.find(f=>f.id===(chat?list.find(c=>c.id===chat.id)?.project:newProject))?.space??chatScope??workspace,
    enabled:!!me?.onedit && demo?.enabled===false && !gate && !reader && !example && !signingOut, chat, common,
    chatVisible:!settings && !sharedVersion && !coauthor && !collections && !openingInvite,
    signingOut:signingOut||otherTabLeaving,
    writingFiles:{
      openSkillMarket:canConsult?query=>tools.openSkillMarket(query):undefined,
      weekly,permit:permitWriting,loadLibrary:loadWritingLibrary,spaces:me?.workspaces,
      files:selectedFiles,
      ...writingSources,
      workspace:chatScope ?? workspace,
      studio:common && demo?.workspace ? {account:demo.workspace,model,models:catalog.filter(m=>m.id!==OFFLINE_MODEL && me?.commonModels?.includes(m.id))} : undefined,
      prepareSummary:(ids,tableOnly)=>{
        if (selected.some(id=>!ids.includes(id)) &&
          !confirm("합칠 문서 목록에 없는 첨부는 이번 요청에서 제외할까요? 업무공간의 원본은 유지됩니다.")) return false;
        select([...ids]);
        if (tableOnly) {
          weekly.summaryIds=undefined;
          const prompt="첨부한 문서의 내용만 원본별로 구분해 표로 정리해 줘. 원본 서식은 합치지 마.";
          I(previous=>!previous.trim() || previous.trim()===weeklyRequest ? prompt :
            previous.includes(prompt) ? previous : previous+"\n"+prompt);
          return true;
        }
        if(!input.trim() || input.trim()===weeklyRequest) weekly.summaryIds=[...ids];
        I(previous=>previous.trim() ? previous : weeklyRequest);
        return true;
      },
      keep:fileUpload,
      pending:navigating,
    },
    suggestShorter:()=>I(prev=>[prev.trimEnd(),"직전 보고서를 한 쪽 분량으로 줄여 줘. 표와 수치, 미확정 조건, 핵심 결론을 유지하고 중복된 설명부터 정리해 줘."].filter(Boolean).join("\n")),
    suggestMemo:batch=>I(prev=>prev.trim()?prev:batch?"선택한 메모를 함께 검토하고 항목별 수정안을 제시해 줘.":"검토 메모를 반영해 선택한 글만 수정해 줘."),
    auth:editorAuth, docs, issue:message=>{
      if(libraryActive.current)libraryIssue(message);
      else editorIssue(message);
    }, refresh,
    read:req, remember,
    importLocal:async (file,space)=>{
      const send=transfer(apiRoot+"/files?workspace="+encodeURIComponent(space),{...uploadHeaders,"X-Open-Personal":"1"},me?.upload_bytes);
      const receipt=await send(file,()=>{});
      await registered([{...receipt,file}]);
      return receipt.id;
    },
    source:(turn,id)=>void see(turn,id),
    ensureChat:async(standalone,resume,space)=>{
      if(standalone){
        const before=priorScope();
        const id=resume ?? (await req("/chats?document=true","POST")).id;
        if(chat?.id!==id){
          stashDraft();
          await load(id);
        }
        if(space!==undefined){
          borrowed.current=!resume && space && before!==space ? {id,before,space} : null;
          setWorkspace(space);
        }
        return id;
      }
      // Opening a document in a new thread should leave draft text and attachments intact.
      const c=await createChat();
      void syncList().catch(()=>setListState("failed"));
      const created=await req("/chats/"+c.id);
      if(!draftStore.bindDocument(c.id,draftRecord))setStorageFailed(true);
      if(!chat)tools.bindDocument(c.id);
      setChat(created);
      return c.id;
    }, download:saveBlob,
    focus:()=>requestComposerFocus(true),
    prepare:()=>{
      setMobileOpen(false);
      W(false);C(false);showSettings(null);
    },
  });
  const blocked = busy || navigating || signingIn || work.blocked;
  const skillAvailable=!studio && work.enabled && !web && !correction;
  const canPickSkill=skillAvailable && work.canPick;
  const mergeBlock=blocked?"진행 중인 작업을 마친 뒤 다시 시도하세요.":
    studio?"스킬 만들기를 닫아 주세요.":!work.enabled?"한글 문서 편집 기능을 사용할 수 없습니다.":
    web||correction?"검색 또는 수정 모드를 해제하세요.":work.automatic||work.shared?.pin?"문서 선택을 해제하세요.":
    !canPickSkill?"현재 문서 연결을 해제하거나 새 대화에서 합쳐 주세요.":"";
  const bundleChat=acceptedChat??chat?.id??"";
  // Search options apply to one unsent question. A previous conversation's
  // selection must never become the default while the next chat is loading.
  function selectSearch(mode?:DraftContext["searchMode"],id=bundleChat,home=model){
    setSearchChoice(mode?{owner:demo?.workspace,id,model:home,mode}:undefined);
  }
  const searchMode=searchChoice?.owner===demo?.workspace && searchChoice?.id===bundleChat ? searchChoice.mode : undefined;
  const sourceLimit=searchMode==="conversation";
  const canOfferWeb = hosted && directChat && !studio && !!info(model)?.webFirst &&
    !sourceLimit && !correction && (!work.attached || !!work.writing || work.intent==="compose" || work.intent==="report");
  const webFirst=searchMode==="web" && searchChoice?.model===model && canOfferWeb;
  useLayoutEffect(()=>{
    if(!navigating && !signingIn && searchChoice && !sourceLimit && !webFirst)setSearchChoice(undefined);
  },[navigating,signingIn,searchChoice,sourceLimit,webFirst]);
  const teams=common&&hosted&&!demo?.enabled?work.teamClient:undefined;
  const worksMenu=useWorksMenu(directChat&&!studio?teams:undefined);
  const [desk,setDesk]=useState<{draft:WorksDraft;ids:string[];workspace?:string|null}>();
  const openWorks=worksMenu?(draft:WorksDraft,ids:string[])=>{
    if(draft.feature&&!worksMenu.features[draft.feature]){E("이 기능의 사용 권한을 다시 확인하세요.");return;}
    setMobileOpen(false);setDesk({draft,ids,workspace:demo!.workspace});
  }:undefined;
  const directory=teams?.openPanel?teams:undefined;
  const pageLeave=useRef<LeaveTool>(null);
  const formUploads=useRef(new WeakMap<File,string>());
  const [form,setForm]=useState<FormStart|undefined>(startForm);
  const pins=useAgentPins(directory);
  const openForm=(file?:File,refs?:File[],accept?:(file:File)=>void,author=false)=>{
    if(!demo?.workspace)return;
    setMobileOpen(false);showSettings(null);setForm({account:demo.workspace,file,refs,accept,author});
  };
  const openCollections=directory?()=>{setMobileOpen(false);showSettings(null);showCollections(true);}:undefined;
  React.useEffect(()=>{
    const query=new URLSearchParams(location.search);
    const route=query.get("forms")??query.get("tool");
    if(!directory||!demo?.workspace||!route||!["collect","fill","manage","cases"].includes(route))return;
    window.history.replaceState(null,"",location.pathname);
    if(route==="collect")showCollections(true);
    else setForm({account:demo.workspace,manage:route==="manage"||route==="cases",cases:route==="cases"});
  },[directory,demo?.workspace]);
  const tools=useChatTools({
    mobile,demo,workspace:sourceSpace,chat:chat?.id,model,canConsult,showInstalled:!!adding,mergeBlock,canPickSkill,blocked,store:draftStore,bundleChat,
    input,setInput:I,fail:E,work,openCollections:directory?agent=>{
      if(agent==="form-fill"){openForm();return;}
      setMobileOpen(false);showSettings(null);showCollections(agent==="weekly-report"?"weekly":true);
    }:undefined,
    removedSkill:()=>{work.restoreWriting(undefined);setLostSkill(true);},
    start:(question,bundle)=>void startChat(undefined,undefined,false,{question,bundle}),
    upload:file=>void navigate(()=>uploadBatch([file])),
    openLibrary:()=>openSettings("library",false,true),
  });
  const {plugins,bundleLink,showSources,selectedSources,skillSource,wrongSource}=tools;
  // Persist references only. Look up the exact editions and skill again in
  // the active account. Never substitute the newest file or reissue a grant.
  const restoredById=useMemo(()=>new Map(restoredFiles.map(f=>[f.id,f])),[restoredFiles]);
  const draftSkill:DraftSkill|undefined=work.off?"off":work.writing?
    ("key" in work.writing.spec && !work.writing.files.length && !work.writing.layoutPin
      ? {key:work.writing.spec.key,sha256:work.writing.spec.sha256}:"reselect"):lostSkill?"reselect":undefined;
  // Interrupted transfers must be explicitly retried or dismissed. Only keep
  // names and order in the tab, never File objects, bytes or upload grants.
  const gaps:DraftGap[]=[
    ...failedFiles.map(({name,at})=>({name,at})),
    ...transfers.flatMap(({file},i)=>failedFiles.some(f=>f.file===file)?[]:[{name:file.name,at:selected.length+i}]),
  ];
  // Credentialed source tokens and editor selections never survive a switch.
  const review=needsReview??(input.trim()?(selectedSources.length?"source":
    (work.automatic||work.editor?.pin||work.shared?.pin||work.intent==="working")?"selection":undefined):undefined);
  const draftContext:DraftContext={
    model,review,workspace,skill:draftSkill,gaps:gaps.length?gaps:undefined,
    autoSources:bundleChat ? undefined : tools.autoSaveFailed ? [] : tools.autoSources,
    searchMode:sourceLimit || webFirst ? searchMode : undefined,
    files:draftFiles(selected,restoredById,filesById),
  };
  const draftRecord=encodeDraft(input,draftContext);
  // Only enumerate conversations returned for this account. Reuse the normal
  // open path to recheck access, the exact editions and the selected skill.
  const otherDraftLabels=useMemo(()=>{
    const items=new Map<string,string>();
    if(hosted && directChat && !signingOut && !otherTabLeaving){
      for(const row of list){
        if(row.studio || row.id===bundleChat)continue;
        const saved=draftStore.restore(row.id);
        const label=draftPreview(saved.text,saved.context);
        if(label)items.set(row.id,label);
      }
    }
    return items;
  },[list,bundleChat,directChat,draftStore,signingOut,otherTabLeaving]);
  const currentPreview=directChat && !studio && !busy && bundleChat ? draftPreview(input,draftContext) : "";
  const pendingLabels=useMemo(()=>currentPreview ? new Map(otherDraftLabels).set(bundleChat,currentPreview) : otherDraftLabels,
    [otherDraftLabels,bundleChat,currentPreview]);
  const resumeQuestion=!bundleChat && !draftRecord && !newProject && !workspace && !example && !navigating &&
    otherDraftLabels.size ? list.find(row=>otherDraftLabels.has(row.id)) : undefined;
  useLayoutEffect(()=>{
    if(!directChat || studio || (busy&&!acceptedChat) || (navigating&&!uploading) || signingOut || otherTabLeaving || example)return;
    setStorageFailed(!draftStore.save(bundleChat,draftRecord));
  },[directChat,studio,busy,acceptedChat,navigating,uploading,signingOut,otherTabLeaving,example,draftStore,bundleChat,draftRecord]);
  async function restoreComposer(id:string,draft:ComposerDraft,home:Model,fallback:Model,enabled=work.enabled) {
    if(hosted)choose(info(draft.context?.model)?.id ?? fallback);
    await restoreChoices(draft.context,home,enabled);
    if(!id)tools.restoreAutoSources(draft.context?.workspace.trim()??"",draft.context?.autoSources);
    const mode=draft.context?.searchMode;
    if(mode==="web" && !info(draft.context?.model)?.webFirst){
      selectSearch();
      setNeedsReview(draft.context?.review??"source");
    }else selectSearch(mode,id,draft.context?.model??fallback);
    I(draft.text);
    C(!!draft.correction);W(false);A(false);
    draftStore.consumed(id,draft);
  }
  async function restoreChoices(context:DraftContext|undefined,home=storage,enabled=work.enabled) {
    const revision=++restoring.current;
    const {files=[],skill,workspace:scope=""}=context??{};
    const {choice,lost}=await resolveDraftSkill(skill,enabled ? (key,sha)=>
      marketSkill({...editorAuth,apiRoot:apiFor(home)},key,sha,false,AbortSignal.timeout(8000)) : undefined);
    if(revision!==restoring.current)throw Error("대화가 변경되었습니다. 초안을 다시 확인하세요.");
    work.restoreWriting(choice);
    if(context?.model && !info(context.model))E("초안에서 사용한 모델을 이용할 수 없습니다. 현재 모델을 확인하세요.");
    setNeedsReview(context?.review);
    setLostSkill(lost);
    setWorkspace(scope);
    setRestoredFiles(files);
    setFailedFiles(context?.gaps??[]);
    setCheckingFiles(!!files.length);
    select(files.map(f=>f.id));
  }
  useEffect(()=>{if(work.writing || work.off)setLostSkill(false);},[work.writing,work.off]);
  const focusChat=example?undefined:chat?.id;
  const [recentFiles,displayRecent]=useState<{client:typeof teams;items:RecentDocument[]}>();
  const [pinRevision,refreshPins]=useState(0);
  const collectionCards=useCollectionCards(directory,
    !studio&&!example&&chat?.turns.some(proposal)?chat.id:undefined,!!collections,
    entry=>{setMobileOpen(false);showSettings(null);showCollections(entry);},
    lastCollectionTurn(chat?.turns));
  useLiveStandby(demo?.liveOrigin,demo?.workspace,!!directory && !work.shared && !work.editor &&
    !signingOut && !otherTabLeaving && !busy && !settings && !coauthor && !collections && !openingInvite,
    !!work.standby?.connected);
  const entered=useRef(false);
  useEffect(()=>{
    if(!invitationDoc||!directory||busy||entered.current||demo?.workspace!==invitationDoc.account)return;
    entered.current=true;
    void invitationPanel(directory,invitationDoc,demo?.liveOrigin)
      .then(panel=>directory.openPanel?.(panel,invitationDoc.clickedAt))
      .catch(()=>E("참여 문서를 열 수 없습니다. 공동편집에서 권한을 확인해 주세요."))
      .finally(()=>setOpeningInvite(false));
  },[invitationDoc,directory,busy,demo?.workspace,demo?.liveOrigin]);
  const liveDoc=work.shared?.live?.status==="online"?work.shared.target.doc.id:undefined;
  useEffect(()=>{
    if(!directory){displayRecent(undefined);return;}
    let active=true;
    let requestNo=0;
    let hasShared=false;
    const reload=()=>{const request=++requestNo;return teamRequest(directory,"/recent-documents"+(focusChat?"?focus="+encodeURIComponent(focusChat):"")).then(items=>{
      if(active&&request===requestNo){hasShared=items.some((d:RecentDocument)=>d.team);displayRecent({client:directory,items});}
    }).catch(()=>{if(active&&request===requestNo)displayRecent(undefined);});};
    const invalidate=()=>{displayRecent(undefined);void reload();};
    const poll=setInterval(()=>{
      if(hasShared&&!document.hidden)void reload();
    },60000);
    const revisited=()=>{if(!document.hidden)invalidate();};
    document.addEventListener("visibilitychange",revisited);
    window.addEventListener("galpi-access-change",invalidate);
    void reload();
    window.addEventListener("focus",reload);
    const changed=(e:StorageEvent)=>{if(e.key==="galpi-access-change"){displayRecent(undefined);void reload();}};
    window.addEventListener("storage",changed);
    return ()=>{active=false;clearInterval(poll);document.removeEventListener("visibilitychange",revisited);window.removeEventListener("galpi-access-change",invalidate);window.removeEventListener("focus",reload);window.removeEventListener("storage",changed);};
  },[directory,libraryRevision,liveDoc,work.editor?.source,pinRevision,focusChat,navigation.version]);
  const documents=directory&&recentFiles?.client===directory?recentFiles.items:undefined;
  const activeTeam=work.shared?.target.doc;
  const pinSource=work.editor?.source;
  const currentPin=activeTeam?documents?.find(r=>r.doc===activeTeam.id):
    documents?.find(r=>r.source===pinSource&&!!pinSource);
  const linkedFiles=focusChat?documents?.filter(d=>d.chat===focusChat||d.chats?.includes(focusChat)):undefined;
  async function visitDocument(d:RecentDocument,pin?:boolean){
    if(!directory)return;
    try{
      if(pin!==undefined){
        await teamRequest(directory,"/recent-documents/"+d.key+"?pinned="+pin,"PUT");
        refreshPins(n=>n+1);return;
      }
      setMobileOpen(false);
      if(d.team&&d.doc){
        const clickedAt=performance.now();
        const current=await teamRequest(directory,"/"+d.team+"?focus="+d.doc);
        const doc=current.docs.find((v:{id:string})=>v.id===d.doc);
        if(!doc||!current.live||!current.panel||!["owner","edit"].includes(current.role))throw Error();
        await directory.openPanel?.({...current.panel,team:d.team,doc,owner:current.role==="owner",allowPrint:true},clickedAt);
      }else if(d.source)await work.openWorkspace({id:d.source,name:d.name,openDirect:true},d.chat);
    }catch{E("문서 상태와 접근 권한을 확인해 주세요.");refreshPins(n=>n+1);}
  }
  const invitations=useInvitationCount(teams);
  const tasks=example?[]:navigation.activity??[];
  const alerts=useAlerts(teams,invitations.count,tasks,hosted&&demo?.accountLogin?demo.workspace??"":"",model,sourceSpace);
  const libraryBody=useRef<HTMLDivElement>(null);
  const inTeam=!!teams && !!teamView;
  function switchLibrary(view:boolean|Doc,link?:typeof sharedVersion) {
    libraryBody.current?.scrollTo(0,0);
    setTeamView(view);
    setSharedVersion(link);
  }
  const documentActions = useDocumentActions(work);
  // Warm Markdown after the chat shell appears, before a long thread is opened.
  useEffect(()=>{
    if (!session || !me || gate || reader) return;
    const idle=()=>{
      warmMarkdown();
    };
    if (typeof requestIdleCallback === "function") {
      const handle=requestIdleCallback(idle,{timeout:1000});
      return ()=>cancelIdleCallback(handle);
    }
    const timer=window.setTimeout(idle,500);
    return ()=>window.clearTimeout(timer);
  },[session,!!me,me?.onedit,gate]);
  const empty = !example && !visible?.turns.length && !busy && !plugins.active;
  const navigationBlocked = navigating || signingIn || work.blocked || sidebarBusy ||
    (busy && !(directChat && acceptedChat && streaming));

  function leaveStream(){
    if(!busy)return true;
    if(navigationBlocked || !sessions.leave())return false;
    setStreaming(false);
    setAcceptedChat(undefined);
    B(false); G(""); P(""); L(""); R("");
    return true;
  }
  const lastTurn = chat?.turns.at(-1);
  const joined=busy && !!rid && lastTurn?.id===rid && lastTurn.status==="running";
  const savedTurns=useMemo(()=>joined ? visible?.turns.slice(0,-1) : visible?.turns,[joined,visible?.turns]);
  const finishEditor=useAction(work.afterSend);

  const shownTask=!busy&&!navigating&&!example&&!gate&&!work.solo&&!(mobile&&(work.visible||mobileOpen))
    &&lastTurn&&lastTurn.status!=="running" ? tasks.find(t=>t.head===lastTurn.id&&t.head_status===lastTurn.status) : undefined;
  // A background tab receiving the final event has not shown the result yet.
  const seenId=shownTask?.head, seenHome=shownTask?.storage;
  useEffect(()=>{
    if(!seenId)return;
    let sent=false;
    const seen=()=>{
      if(sent||document.visibilityState!=="visible")return;
      sent=true;
      void req("/runs/"+seenId+"/seen","POST",undefined,seenHome).then(()=>{
        setNavigation(old=>({...old,activity:old.activity?.filter(t=>t.head!==seenId)}));
      }).catch(()=>{sent=false;});
    };
    seen();
    document.addEventListener("visibilitychange",seen);
    window.addEventListener("online",seen);
    return ()=>{
      document.removeEventListener("visibilitychange",seen);
      window.removeEventListener("online",seen);
    };
  },[seenId,seenHome,req]);
  const backgroundTurn = !busy && directChat && !example && lastTurn?.status==="running" ? lastTurn : undefined;
  const [stopRequested,setStopRequested]=useState<string>();
  const stoppingCurrent=!!stopRequested && stopRequested===(rid || backgroundTurn?.id);
  const stopFailed=useAction((turn:string)=>{
    if(stopRequested!==turn)return;
    setStopRequested(undefined);
    if(sessions.current?.turn===turn || backgroundTurn?.id===turn)editorIssue(stopUnconfirmed);
  });
  useEffect(()=>{
    if(lastTurn?.id && lastTurn.status!=="running"){
      setStopRequested(previous=>previous===lastTurn.id ? undefined : previous);
      editorIssue(previous=>previous===checkingSavedTurn || previous===stopUnconfirmed ? "" : previous);
    }
  },[lastTurn?.id,lastTurn?.status]);
  const hasBackground = !!backgroundTurn || navigation.running || list.some(row=>row.head_status==="running");
  const pollChatList = useAction(syncList);
  // The server owns accepted turns. While visible, poll only the lightweight
  // navigation list and reload a selected transcript once its head finishes.
  useEffect(()=>{
    if (!directChat || !session || !hasBackground || busy || navigating || gate || example) return;
    let alive=true;
    let timer:ReturnType<typeof setTimeout>;
    const id=chat?.id, turn=backgroundTurn?.id;
    const fastUntil=turn && backgroundTurn?.answer ? Date.now()+12000 : 0;
    // The first read can arrive before the stop is committed. Only accelerate
    // a few successful reads that still show this exact turn as running.
    const stopChecks=stoppingCurrent ? [230,480] : [];
    async function check() {
      let delay=Date.now()<fastUntil ? 1500 : 4000;
      try {
        if (document.visibilityState!=="visible" || !navigator.onLine) return;
        const rows=await pollChatList();
        if (!alive || !id || !turn) return;
        const row=rows.find(r=>r.id===id);
        if (!row && !studio) {
          setChat(old=>old?.id===id && old.head===turn ? null : old);
          E("다른 기기에서 이 대화가 삭제되었습니다. 입력 중인 내용은 남아 있습니다.");
          return;
        }
        if (row?.head===turn && row.head_status==="running") {
          delay=stopChecks.shift() ?? delay;
          return;
        }
        const [update,memories,files]=await Promise.all([
          req(recentChatPath(id)),req("/memories").catch(()=>null),currentFileUpdate().catch(()=>null),
        ]);
        if (!alive) return;
        setChat(old=>old?.id===id && old.head===turn ? update : old);
        if (update.head===turn && update.turns.at(-1)?.status==="interrupted")
          E(update.turns.at(-1)?.answer ? "작성이 중단되어 저장된 부분까지 불러왔습니다." : "첫 출력 전에 작성이 중단됐습니다.");
        if (memories) setMem(memories);
        if (files) setDocs(files);
      } catch { /* Transient connectivity: the next poll or account resume retries. */ }
      finally { if (alive) timer=setTimeout(check,delay); }
    }
    timer=setTimeout(check,stoppingCurrent ? 180 : 1000);
    return ()=>{alive=false;clearTimeout(timer);};
  },[directChat,session,hasBackground,busy,navigating,gate,example,studio,chat?.id,backgroundTurn?.id,backgroundTurn?.answer,stoppingCurrent,req,pollChatList]);
  // Returning to this device can reveal a later turn from another browser.
  // Refresh data only. Never replay a send or reset the open editor/composer,
  // file chips, unsent draft or chosen model.
  useEffect(()=>{
    if (!common || !session || blocked || uploading || example || gate) return;
    return onAccountResume(async valid=>{
      const epoch=++libraryEpoch.current;
      try {
        const [rows,user,files,memories] = await Promise.all([
          syncList(), req("/me"), currentFileUpdate(), req("/memories")
        ]);
        if(!valid() || libraryEpoch.current!==epoch) return;
        refreshPages(n=>n+1);setMe(user); setDocs(files); setMem(memories); setLibraryState("ready");
        const remote=rows.find((r:Chat)=>r.id===chat?.id);
        // Studio transcripts are intentionally absent from ordinary navigation.
        if(!chat || chat.studio) return;
        if(!remote && !chat.head && !chat.title)return;
        if(!remote){
          if(!work.editor)setChat(old=>old?.id===chat.id?null:old);
          E("다른 기기에서 이 대화가 삭제되었습니다. 입력 중인 내용은 남아 있습니다.");
          return;
        }
        if(remote.head===chat.head && chat.turns.at(-1)?.status!=="running") return;
        const update:Chat=await req(recentChatPath(chat.id));
        if (!valid() || libraryEpoch.current!==epoch) return;
        setChat(old=>old?.id===chat.id && old.head===chat.head ? update : old);
        if (update.head!==chat.head) E("다른 기기에서 이어 쓴 대화를 불러왔습니다. 전송 전에 새 답변을 확인하세요.");
      } catch(e) {
        if(valid() && libraryEpoch.current===epoch) E(String(e));
      }
    });
  },[session,storage,common,chat?.id,chat?.head,blocked,uploading,example,gate,work.editor]);
  // Keep only the actual conversation, editor and personal decision references
  // hot. Other workspace pages must not replace an attachment in the composer.
  const activeKey=JSON.stringify([...new Set([
    ...selected,origin,work.editor?.source,work.writing?.fromLibrary,
    ...(chat?.turns.flatMap(t=>[...t.attachments,...(proposal(t)?.files??[]),...t.refs.map(r=>r.source)])??[]),
    ...(settings==="memories"?mem.flatMap(m=>m.kind==="decision"&&m.applied?[m.applied]:[]):[])
  ].filter((id):id is string=>!!id&&id.startsWith("D")))]);
  const choosingFiles=!!work.chooser || (work.visible&&!work.editor&&!work.shared);
  useEffect(()=>{
    const ids:string[]=JSON.parse(activeKey);
    activeIds.current=ids;
    if(!common||!session||gate||!ids.length){setCheckingFiles(false);return;}
    let current=true;
    req("/account/library/lookup","POST",{ids},storage,AbortSignal.timeout(15000)).then(rows=>{
      if(current)setDocs(old=>mergeDocs(old.filter(d=>!ids.includes(d.id)),rows));
    }).catch(()=>{
      if(!current)return;
      if(restoredById.size)setDocs(old=>old.filter(d=>!restoredById.has(d.id)));
      if(!restoredById.size)E("연결된 파일을 확인할 수 없습니다.");
    }).finally(()=>{if(current)setCheckingFiles(false);});
    return ()=>{current=false;};
  },[common,session,gate,activeKey,req,restoredById,lookupRetry]);
  // Existing skill and compilation pickers require the full set of originals.
  useEffect(()=>{
    if(!choosingFiles||!common||gate)return;
    let current=true;
    loadWritingLibrary()
      .catch(()=>{if(current)E("문서 선택 목록을 불러오지 못했습니다.");});
    return ()=>{current=false;};
  },[choosingFiles,common,gate,loadWritingLibrary]);
  const slash=useSkillShortcuts(inputEl, canPickSkill && me && !blocked && !work.chooser ? work.auth : undefined,
    input, I, work.compose);
  // Selection capture temporarily disables the composer. Wait for React to
  // commit the enabled field and dismiss the picker before moving focus.
  useEffect(() => {
    if (!focusComposer || blocked) return;
    requestComposerFocus(false);
    inputEl.current?.focus();
  }, [focusComposer, blocked]);
  const sidebar = !reader && (mobile ? mobileOpen : !collapsed);
  const unavailable=(id:string)=>unavailableFile(filesById.get(id),restoredById.get(id),directChat,scopeIssue);
  const scopeIssue=(file:Doc)=>common?fileScopeIssue(file,sourceSpace,me?.workspaces,!!me?.personalize&&!threadOnly):"";
  // A saved guide travels only with its visible selection. Unlinking leaves
  // the files the user personally attached untouched.
  const linked = work.writing?.fromLibrary;
  const outgoing = linked && !selected.includes(linked) ? [...selected,linked] : selected;
  const [removed,setRemoved]=useState<Doc>();
  useEffect(()=>{setRemoved(undefined);},[chat?.id,settings,busy,workspace]);
  useEffect(()=>{
    if(!removed)return;
    const timer=setTimeout(()=>setRemoved(undefined),8000);
    return ()=>clearTimeout(timer);
  },[removed]);
  const references=outgoing.flatMap(id=>{
    const file=filesById.get(id), restored=restoredById.get(id);
    return file && (!restored||restored.version===file.version)?[file]:[];
  });
  const editing=work.attached && work.intent==="working"?work.current:null;
  const different=editing?references.filter(f=>sameDocument(editing,f)&&f.version!==editing.version):[];
  const awaitingPermission = !!needsReview || gaps.length>0 || checkingFiles || lostSkill || outgoing.some(unavailable);
  const summaryMissing=input.trim()===weeklyRequest && !!weekly.summaryIds?.some(id=>!selected.includes(id));
  const messageLength=useMemo(()=>{
    if(input.length<10000)return input.length;
    return input.length-(input.match(/[\u{10000}-\u{10FFFF}]/gu)?.length??0);
  },[input]);
  const messageLimit=200000;
  const tooLong=messageLength>messageLimit;
  const canSend = !scopeSaving && !tooLong && !work.automaticPending && !work.invalidRange && !work.stale && !summaryMissing && !blocked && !backgroundTurn && !!me && approvedForSend && !!input.trim() && !awaitingPermission && !work.needsGrant && !work.missingFile;

  function closeSidebar() {
    if (mobile) setMobileOpen(false);
    else setCollapsed(true);
    requestAnimationFrame(() => sidebarButton.current?.focus());
  }
  function goToEnd() {
    const pane = transcript.current;
    stick.current = true;
    setShowDown(false);
    if (pane) pane.scrollTop = pane.scrollHeight;
  }
  async function loadOlder() {
    if(!chat?.has_older||olderRequest.current||blocked||example)return;
    const current=chat;
    const token=current.id+":"+current.turns[0].id;
    olderRequest.current=token;setLoadingOlder(true);
    try {
      const page=await readOlder(path=>req(path),current);
      if(!page||olderRequest.current!==token)return;
      const turn=current.turns[0].id;
      const node=document.getElementById(turn);
      if(node)prependAnchor.current={chat:current.id,turn,top:node.getBoundingClientRect().top};
      stick.current=false;
      setChat(old=>old?.id===current.id && old.head===current.head && old.turns[0]?.id===turn
        ? {...old,has_older:page.has_older,turns:[...page.turns,...old.turns]}:old);
    } catch(e) {if(olderRequest.current===token)E(String(e));}
    finally {if(olderRequest.current===token){olderRequest.current=undefined;setLoadingOlder(false);}}
  }
  useLayoutEffect(()=>{
    const anchor=prependAnchor.current;
    if(!anchor)return;
    prependAnchor.current=undefined;
    const node=document.getElementById(anchor.turn),pane=transcript.current;
    if(node&&pane&&chat?.id===anchor.chat)pane.scrollTop+=node.getBoundingClientRect().top-anchor.top;
  },[chat?.turns]);
  useEffect(()=>{olderRequest.current=undefined;setLoadingOlder(false);},[chat?.id]);
  useLayoutEffect(() => {
    const field = inputEl.current;
    if (!field) return;
    fitComposerHeight(field);
  }, [input, example, busy, mobile, acceptedChat]);
  useLayoutEffect(() => {
    if (example) {
      transcript.current?.scrollTo({top: 0});
      setShowDown(false);
    } else if (!busy) goToEnd();
  }, [chat?.id, example]);
  useLayoutEffect(() => {
    if (stick.current && !example) goToEnd();
  }, [live, busy, chat?.head, example, input, selected]);
  useLayoutEffect(()=>{
    if(!jump)return;
    if(jump.chat!==chat?.id||example){setJump(undefined);return;}
    const node=document.getElementById(jump.turn);
    if(!node||!transcript.current?.contains(node))return;
    stick.current=false;
    node.tabIndex=-1;
    // A repeated question normally stays folded until its text is the search hit.
    const repeated=jump.question && node.querySelector<HTMLDetailsElement>("details.retry-question");
    if(repeated)repeated.open=true;
    node.classList.add("search-landing");
    node.focus({preventScroll:true});
    node.scrollIntoView({block:"start"});
    return ()=>node.classList.remove("search-landing");
  },[jump,chat?.id,example]);
  // Deferred Markdown, tables and document cards can change height after paint.
  useLayoutEffect(() => {
    const pane = transcript.current;
    if (example || !pane?.firstElementChild || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(()=>{
      if (stick.current) pane.scrollTop = pane.scrollHeight;
    });
    observer.observe(pane.firstElementChild);
    return ()=>observer.disconnect();
  }, [empty,example,chat?.id]);
  useLayoutEffect(() => {
    const change = () => { setMobile(mobileWidth.matches); setMobileOpen(false); };
    mobileWidth.addEventListener("change", change);
    // The viewport can cross the breakpoint between the first render and subscription.
    change();
    return () => mobileWidth.removeEventListener("change", change);
  }, []);
  useEffect(() => {
    if (!demo || gate || (!demo.enabled && !me) || !!evidence || settings) return;
    const keys = (e: KeyboardEvent) => {
      if (e.isComposing) return;
      if ((e.ctrlKey || e.metaKey) && e.key==="/" && !e.altKey && !e.shiftKey &&
          !e.defaultPrevented && !document.querySelector("dialog[open]") &&
          !(e.target instanceof HTMLElement && (e.target.isContentEditable || e.target.closest("textarea,input,select")))) {
        e.preventDefault();
        showShortcuts(true);
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if(!document.querySelector("dialog[open]"))setSearchOpen(true);
      }
    };
    window.addEventListener("keydown", keys);
    return () => window.removeEventListener("keydown", keys);
  }, [demo, gate, me, mobile, evidence, settings]);
  useLayoutEffect(() => {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
  }, [dark]);
  useEffect(()=>{
    const sync=(event:StorageEvent)=>{
      if(event.key==="galpi-theme" && event.storageArea===localStorage)setDark(initialDark());
    };
    window.addEventListener("storage",sync);
    return ()=>window.removeEventListener("storage",sync);
  },[]);
  useEffect(() => {
    if (!copied) return;
    const timeout = window.setTimeout(() => setCopied(null), 2000);
    return () => window.clearTimeout(timeout);
  }, [copied]);
  const selectedEditor=work.automatic ? work.shared??work.editor : work.shared?.pin?work.shared:work.editor?.pin||work.intent==="working"?work.editor:undefined;
  const questionTarget=useRef<typeof selectedEditor>(undefined);
  useEffect(()=>{
    if(!input.trim()||selectedEditor)questionTarget.current=selectedEditor;
  },[input,selectedEditor]);
  async function send(
    id = chat?.id,
    parent = chat?.head ?? null,
    text = input,
    files = outgoing,
    scope = workspace,
    retry?: Turn,
    continuing=false,
  ) {
    if(text===input && tooLong)return;
    if(!retry && awaitingPermission)return;
    if (!retry && text===input && plugins.select()) return;
    if (scopeSaving || studio || !approvedForSend || !me || !text.trim() || sessions.current || busy || navigating || backgroundTurn) return;
    if(!retry && tools.autoSaving){E("자동 검색 설정을 저장한 뒤 다시 보내세요.");return;}
    if(!retry && skillSource && (wrongSource || (skillSource.required && !selectedSources.length))) {
      if(canConsult) showSources();
      else E("이 스킬에 필요한 자료를 조회할 수 없습니다. 모델과 사용 권한을 확인해 주세요.");
      return;
    }
    if(!retry&&questionTarget.current&&questionTarget.current!==selectedEditor){
      if(!confirm("문서 또는 선택한 글의 연결이 변경됐습니다. 취소하면 질문이 남습니다. 원래 대상 없이 현재 상태로 전송할까요?"))return;
      questionTarget.current=undefined;
    }
    if (!retry && directChat && !example && !work.automatic && !work.editor?.pin && !work.shared?.pin) {
      const kind=composeHint(text,!!selectedSources.length || !!files.length || !!(work.editor?.name && !work.editor.untouched) ||
        !!chat?.turns.some(t=>t.status==="completed" && t.attachments.length>0));
      if (kind) {setHint({kind,text,chat:id}); return;}
    }
    setHint(undefined);
    const blockedFile=files.find(unavailable);
    if (blockedFile!==undefined) {
      E(draftFileIssue(filesById.get(blockedFile),restoredById.get(blockedFile),directChat,scopeIssue));
      return;
    }
    stick.current = true;
    warmMarkdown();
    const sentAt=performance.now();
    const stream=sessions.begin(text,!!retry,sentAt);
    if(!stream)return;
    setStartedAt(sentAt);
    B(true);
    let visible=false, watchAccepted=false;
    let started:string|undefined;
    const mark=(label:string)=>requestAnimationFrame(()=>performance.measure("대화 · "+label,{start:sentAt}));
    let auto: Awaited<ReturnType<typeof work.beforeSend>> | undefined;
    P(text);
    L("");
    G(stream.step);
    R("");
    E("");
    try {
      const firstSend=!id && hosted && common && !newProject && !retry && !parent && !work.editor;
      if (!id && !firstSend) {
        const c = await createChat();
        id = c.id;
      }
      if(!sessions.owns(stream))return;
      const only=directChat && retry?.receipts?.some(r=>r.currentOnly);
      const edit=await work.beforeSend(id ?? "",retry,text);
      if(edit.automatic)auto=edit;
      if(!sessions.owns(stream))return;
      if(only && edit.context && edit.context.mode!=="compose")
        throw Error("이번 질문과 첨부만 사용하려면 편집 중인 문서 선택을 해제해 주세요.");
      const requestFiles = edit.context?.mode==="file" && work.current
        ? [...new Set([...files,work.current.id])]
        : edit.context?.mode==="form" || edit.context?.mode==="working" || edit.exactReplacement!==undefined
          ? files.filter(id=>id!==edit.editor?.source) : files;
      const requestWeb = !retry && web, requestCorrection = !retry && correction;
      watchAccepted=directChat && common && !edit.context && !selectedSources.length && !requestWeb;
      const pendingNote=noteTask.current;
      const turnHeaders={...auth,"X-Galpi-Trace":traceId()};
      stream.transport=new AbortController();
      const res = await postTurn(apiRoot + "/chats/" + (id ?? "new") + "/send", turnHeaders, {
        text:edit.pin?.memo && !edit.pin.memoBatch ? text+"\n\n참고할 검토 메모 "+JSON.stringify(edit.pin.memo) : text,
        model: hosted ? model : undefined,
        parent,
        files:requestFiles,
        connectors:!retry && selectedSources.length ? selectedSources.map(item=>item.token) : undefined,
        auto_sources:tools.autoSaveFailed ? [] : !retry && !parent ? tools.autoSources : undefined,
        current_only:only || undefined,
        conversation_only:(!retry && sourceLimit) || undefined,
        onedit:edit.automatic && edit.context?.mode==="edit" ? {...edit.context,autoSelection:true} :
          edit.pin?.memoBatch ? {...edit.context,memoBatch:edit.pin.memoBatch.map(memoPayload)}:edit.context,
        writing_mode:requestWeb || requestCorrection ? undefined : edit.writingMode,
        approve: approvedForSend,
        use_attached: directChat && requestFiles.length ? true : undefined,
        ...(hosted ? {auto_tools: true,
          web_first: (!retry && canOfferWeb && webFirst) || undefined} : {history: history && !requestWeb, web:requestWeb, correction:requestCorrection}),
        workspace: !parent && !requestWeb ? scope.trim() || null : null,
        retry_of:directChat && !continuing ? retry?.id : undefined,
        resume_of:continuing ? retry?.id : undefined,
      }, {signal:stream.transport.signal,preview:!!demo?.enabled, common:!!common, receipt:directChat ? receipt : undefined,
        commonOpenings:firstSend ? me.commonModels?.filter(home=>info(home)).map(home=>apiFor(home)+"/chats/new/send") : undefined,
        opening:!!firstSend && !edit.context && !selectedSources.length && !requestWeb});
      if(!sessions.owns(stream))return;
      if (firstSend) {
        id=res.headers.get("X-Galpi-Chat") ?? undefined;
        started=res.headers.get("X-Galpi-Turn") ?? undefined;
        if(!id) {
          fetchList();
          throw Error("새 대화가 생성됐는지 목록에서 확인해 주세요.");
        }
      }
      if (directChat) {
        if(!retry) {
          if(!chat&&id)bundleLink.bind(id,true);
          setRewrite(undefined);
          draftStore.discard(chat?.id??"");
          setNeedsReview(undefined);
          select([]);setRestoredFiles([]);setLostSkill(false);
          tools.clearSources();
          I("");
        }
        setAcceptedChat(id);
      }
      if (!retry) selectSearch();
      if(!retry)work.accepted();
      const done = await readReply(res.body, sessions.view(stream,id,{
        start:turn=>{
          R(turn);
          if(!parent&&pendingNote?.revision&&pendingNote.space===scope&&text.startsWith(pendingNote.prompt)&&!requestWeb){
            setNoteReview({turn,revision:pendingNote.revision});
          }
          if(!retry&&noteTask.current===pendingNote)noteTask.current=undefined;
          if(directChat){
            setStreaming(true);
            void pollChatList().catch(()=>setListState("failed"));
          }
        },
        progress:G,
        text:value=>{
          L(value);
          if(!visible && value){visible=true;mark("첫 출력");
            requestAnimationFrame(()=>measureOps(turnHeaders,"chat.paint",{durationMs:performance.now()-sentAt}));}
        },
      }));
      if(!sessions.end(stream))return;
      setStreaming(false);
      if(done.commitSeconds!=null)performance.measure("대화 · 저장 및 색인 요청",{
        end:performance.now(),duration:done.commitSeconds*1000,
      });
      mark("응답 수신 완료");
      const proposal: WorkingEdit | undefined = done.documentProposal && {turn:done.turn,target:done.documentProposal};
      const formatFailure=(done.status==="incomplete" || done.status==="failed") && done.receipts?.some(r=>r.operation==="policy_format");
      if(done.error==="provider_price_limit"&&!formatFailure)setPricePause({id:model});
      if (done.error && !formatFailure) E(/^(editor_|form_)/.test(done.error)
        ? explain(Error(done.error)) : responseNotice(done.error));
      // Reload independent snapshots together. A text-only account turn does not
      // invalidate the whole file catalog (or its editor links and templates).
      const current=load(id!,storage,stream.turn,!!retry);
      void syncList().catch(()=>setListState("failed"));
      const update=common && !requestFiles.length && !edit.context
        ? req("/memories").then(setMem) : refresh();
      const [latest]=await Promise.all([current,update.catch(()=>{
        E("대화는 저장됐지만 자료를 새로 불러오지 못했습니다.");
      })]);
      // Never preview a different device's answer against this editor selection.
      if(!sessions.owns(stream))return;
      const saved = latest.turns.find(t=>t.id===stream.turn);
      if (formatFailure && saved) E(policyFormatNotice(done.error,saved));
      await finishEditor(edit,saved,proposal,!!retry);
      mark("대화 갱신 완료");
    } catch (e) {
      if(!sessions.end(stream))return;
      setStreaming(false);
      const interrupted = e instanceof StreamInterrupted;
      // An intentional local abort is not a broken connection. The transcript
      // remains authoritative even if the server finished just before the stop.
      const stopping=stream.transport?.signal.aborted===true;
      const accepted=stream.turn ?? started;
      const recover = directChat && !!accepted && !!id &&
        (interrupted || e instanceof TemporaryReadFailure || e instanceof TypeError);
      if(!stopping)E(recover ? "연결이 끊겨 저장된 대화를 다시 확인하고 있습니다." : interrupted ? directChat ? "연결이 끊겼습니다. 대화를 다시 열어 저장된 내용과 작업 상태를 확인하세요."
        : "응답 연결이 끊겼습니다. 대화의 저장 상태를 확인한 뒤 다시 요청하세요."
        : e instanceof TypeError && !navigator.onLine ? "인터넷 연결을 확인하고 대화 기록을 다시 열어 주세요."
        : work.attached ? explain(e) : String(e));
      if (id) {
        try {
          const path = recentChatPath(id);
          const restored: Chat = recover
            ? await recoverTranscript(signal=>req(path,"GET",undefined,storage,signal),watchAccepted ? ()=>{
                // Keep the already displayed text and next draft with this
                // accepted chat. Navigation can now end the read-only wait.
                const signal=sessions.watch(stream,id!,accepted!);
                setStreaming(true);
                G("저장된 대화 확인 중");
                E("연결이 복구되면 저장된 답변을 불러옵니다. 다른 대화로 이동해도 됩니다.");
                return {signal,visible:()=>document.visibilityState==="visible" && navigator.onLine};
              } : undefined)
            : await req(path);
          if(!sessions.owns(stream) || restored.id!==id)return;
          setChat(restored);
          if(recover) {
            E(previous=>stopping && previous===stopUnconfirmed ? previous : "");
            void syncList().catch(()=>setListState("failed"));
          }
          if(interrupted || recover){
            const status=recoveredTurnStatus(restored,id,accepted,directChat,parent,text);
            if(status==="completed"){
              if(!stopping)E("연결이 끊겨 서버에 저장된 답변을 불러왔습니다.");
              if(!directChat && !retry) I(current => current === text ? "" : current);
              if(!retry) select([]);
              if(!recover) void syncList().catch(()=>setListState("failed"));
            } else if (status==="running") {
              if(!stopping)E(directChat ? checkingSavedTurn
                : "서버에서 아직 처리 중입니다. 다시 보내기 전에 대화를 다시 열어 확인하세요.");
              if (directChat) {
                if(!retry) select([]);
                if(!recover) void syncList().catch(()=>setListState("failed"));
              }
            }
          }
        } catch {
          if(recover && sessions.owns(stream)) E("저장 상태를 확인하지 못했습니다. 다시 보내기 전에 대화를 열어 확인하세요.");
        }
      } else if (directChat) void syncList().catch(()=>setListState("failed"));
    } finally {
      // Only a live review owns the temporary selection after this send.
      // Never release a new selection or leave edit mode pinned on interruption.
      try {
        if(auto?.pin){
          if(auto.shared?.pin===auto.pin && !auto.shared.review)await auto.shared.clear();
          if(auto.editor?.pin===auto.pin && !auto.editor.review)await auto.editor.release();
        }
      } finally {
        const owner=sessions.finish(stream);
        if(owner==="background")void pollChatList().catch(()=>setListState("failed"));
        if(owner==="foreground"){
          setAcceptedChat(undefined);
          B(false);
          if (!mobile) requestAnimationFrame(() => {
            // The user may already be selecting the next passage while chat data refreshes.
            if (document.activeElement?.closest(".onedit-pane") || window.getSelection()?.isCollapsed===false) return;
            inputEl.current?.focus({preventScroll:true});
          });
          G("");
          P("");
          L("");
          R("");
        }
      }
    }
  }
  // Recover text in this chat only. Neither a new send nor a document approval.
  function restoreDraft(text:string) {
    if (!chat || example || blocked || backgroundTurn) return false;
    if (input && input!==text && !confirm("입력 중인 내용을 최초 원고로 바꿀까요?")) return false;
    setHint(undefined);
    I(text);
    requestComposerFocus(true);
    return true;
  }
  async function repeatQuestion(t: Turn, regen: boolean|"continue") {
    if (!chat || chat.studio) return;
    if (regen && offline) { E(OFFLINE_NOTICE); return; }
    if (regen==="continue") {
      if (!approvedForSend) { E("이어서 작성할 내용을 모델에 전송하도록 먼저 승인하세요."); return; }
      if (t.model!==model) { E("중단된 답변을 작성하던 모델로 전환해 주세요."); return; }
      if (!confirm("원래 질문과 저장된 답변, 기존 첨부를 같은 모델에 보내 이어서 작성할까요? 새 요청으로 사용량이 집계됩니다.")) return;
      await send(chat.id,t.id,"중단된 답변에서 이미 작성한 부분은 반복하지 말고 끊긴 지점부터 나머지만 이어서 작성해 주세요.",t.attachments,t.workspace,t,true);
      return;
    }
    const doc = t.receipts?.find(r => r.documentMode)?.documentMode;
    const pinned = doc === "edit" || doc === "ask" || doc === "working";
    if (regen && !pinned && !approvedForSend) {
      E("재생성할 내용을 모델에 전송하도록 먼저 승인하세요.");
      return;
    }
    // Regenerate in this chat without touching a draft (even an identical one).
    // Document selections require an explicit new selection and a separate send.
    if (regen && !pinned) {
      await send(chat.id, chat.head, t.question, t.attachments, t.workspace, t);
      return;
    }
    if (((input && input !== t.question) || selected.length || selectedSources.length || draftSkill || failedFiles.length) &&
        !confirm("입력 중인 내용과 첨부를 이전 질문으로 바꿀까요?")) return;
    setNeedsReview(undefined);
    setRewrite({id:chat.id,text:input,context:draftContext});
    setFailedFiles([]);
    setCheckingFiles(false);
    I(t.question);
    select(t.attachments);
    setRestoredFiles([]);
    tools.clearSources();
    C(false);
    W(false);
    EV("");
    if (pinned) {
      work.repeatMode(doc);
      E(doc === "working" ? (work.intent==="working" ? "현재 작업본이 연결되어 있습니다. 질문을 확인한 뒤 보내세요." : "최신 작업본을 연결해 다시 보내세요.") : "최신 문서에서 필요한 부분을 다시 선택한 뒤 보내세요.");
      requestComposerFocus(true);
      return;
    }
    requestComposerFocus(true);
  }
  const uploadHeaders=common?{...auth,"X-Library-Delta":"1"}:auth;
  const transmit = transfer(apiRoot + "/files",uploadHeaders,me?.upload_bytes);
  async function registered(items:UploadItem[]){
    if(!items.some(i=>i.id))return;
    notifyLibraryChanged();
    if(common && items.every(i=>!i.id || i.doc)){
      remember(items.flatMap(i=>i.doc?[i.doc]:[]));
    }else await refresh();
  }
  async function fileUpload(file: File) {
    const receipt=await transmit(file,()=>{});
    await registered([{...receipt,file}]);
    return receipt.id;
  }
  async function uploadBatch(files: File[], retry?:FailedAttachment) {
    try {
      const results = await uploadFiles(files,transmit,setTransfers);
      const added = results.flatMap(item=>item.id ? [item.id] : []);
      const errors=results.flatMap(({file,error},i)=>error?[{name:file.name,file,error,at:retry?.at??selected.length+i}]:[]);
      setFailedFiles(old=>[...old.filter(item=>item!==retry),...errors]);
      if (added.length) {
        select(old=>{
          const next=old.slice();
          next.splice(retry?.at??next.length,0,...added);
          return [...new Set(next)];
        });
        await registered(results);
      }
    } finally {
      setTransfers([]);
    }
  }
  async function uploadWorkspaceFiles(files:File[],space:string,update:(items:UploadItem[])=>void,base?:Doc) {
    NV(true);
    try {
      const url=apiRoot+"/files"+(me?.workspaces ? "?workspace="+encodeURIComponent(space) : "");
      const headers=base?.historyToken?{...uploadHeaders,"X-Version-Base":base.id,"X-Version-Token":base.historyToken}:uploadHeaders;
      const results=await uploadFiles(files,transfer(url,headers,me?.upload_bytes),update);
      await registered(results);
      return results;
    } finally { NV(false); }
  }
  async function manageWorkspace(path:string,method:string,body?:unknown) {
    if(method==="PUT"&&/^\/files\/[^/]+\/workspace$/.test(path)){
      // Refresh the search independently of the chat's attachment cache.
      // Waiting for unrelated memories and account reads must not block opening a document.
      try{
        const result=await work.changeFileAccess(()=>req(path,method,body));
        notifyLibraryChanged();
        refreshPages(n=>n+1);
        const epoch=++libraryEpoch.current;
        void currentFileUpdate().then(files=>{
          if(epoch===libraryEpoch.current)setDocs(files);
        }).catch(()=>{if(epoch===libraryEpoch.current)E("이동은 완료됐습니다. 대화에 첨부된 파일 정보는 다시 확인하세요.");});
        return result;
      }catch(err){
        if(err instanceof TypeError || err instanceof DOMException)
          throw Error("연결이 지연되어 이동 결과를 확인하지 못했습니다. 파일 위치를 확인한 뒤 다시 시도하세요.",{cause:err});
        throw err;
      }
    }
    if(method==="POST" && /^\/files\/[^/]+\/versions$/.test(path)){
      // A committed version change must not depend on account or memory reads.
      const result=await req(path,method,body);
      notifyLibraryChanged();
      refreshPages(n=>n+1);
      const epoch=++libraryEpoch.current;
      const update=currentFileUpdate().then(files=>{
        if(epoch===libraryEpoch.current)setDocs(files);
      }).catch(()=>{
        if(epoch===libraryEpoch.current)setLibraryState("failed");
      });
      if(!common)await update;
      return result;
    }
    if(path==="/workspaces/order") {
      const ordered=await req(path,method,body) as Space[];
      setMe(old=>old&&old.workspaces===me?.workspaces?{...old,workspaces:ordered}:old);
      if(hosted)await syncList();
      return ordered;
    }
    NV(true);
    try {
      const changesAccess=path==="/workspace-bin"||(path==="/workspaces/discovery"&&!(body as {enabled:boolean}).enabled);
      const value=await (changesAccess?work.changeFileAccess(()=>req(path,method,body)):req(path,method,body));
      if(method!=="GET")notifyLibraryChanged();
      if((path==="/workspaces" && method==="DELETE")||path==="/workspace-bin") {
        const removed=(body as {workspace:string}).workspace;
        setWorkspace(old=>old===removed?"":old);
      }
      await refresh();
      if(hosted&&(path==="/workspaces"||path.startsWith("/workspace-bin")||path==="/workspace-hub"))await syncList();
      return value;
    } finally { NV(false); }
  }
  function dismissFailure(item:FailedAttachment) {
    setFailedFiles(old=>old.filter(f=>f!==item));
  }
  async function fileDownload(d: Pick<Doc,"id" | "name">, archive = false) {
    const id = encodeURIComponent(d.id);
    if(!archive) {
      const blob=await downloadFile(apiRoot + "/files/" + id + "/download",auth,downloadBlob).catch(e=>{
        if(e instanceof TypeError) throw Error("다운로드가 중단됐습니다. 연결이 복구되면 원본 다운로드를 다시 누르세요.");
        throw e;
      });
      saveBlob(blob,d.name);
      return;
    }
    const r=await fetch("/api/demo/archive/files/" + id, {cache:"no-store"});
    if (r.status === 401) {
      returnToEntry();
      setArchiveError("보관함 열람 시간이 지났습니다. 다시 접속해 주세요.");
      return;
    }
    if (!r.ok) throw Error("원본을 열 수 없습니다");
    saveBlob(await r.blob(), d.name);
  }
  async function see(turn:string,number:number,start=1) {
    const request=++evidenceId.current;
    setReadingSource(true);
    try { await resolveSource(turn,number,start,request); }
    catch {
      if(request!==evidenceId.current)return;
      EV("원문을 열지 못했습니다. 다시 시도한 뒤에도 열리지 않으면 자료 권한과 보존 여부를 확인하세요.");
      setRetrySource({turn,number,start});
    } finally { if(request===evidenceId.current)setReadingSource(false); }
  }
  async function resolveSource(turn:string,number:number,first:number,request:number) {
    const r: Ref & ConnectorEvidence = await req("/turns/" + turn + "/references/" + number);
    if(request!==evidenceId.current)return;
    let doc=filesById.get(r.source);
    if(common&&r.source.startsWith("D")){
      const [latest]=await lookup([r.source]).catch(()=>[]);
      if(request!==evidenceId.current)return;
      if(latest){remember([latest]);doc=latest;}
    }
    const version=doc?.version??r.version;
    const label=r.source.startsWith("D") ? ["S"+number,doc&&workspaceTitle(me?.workspaces,doc.workspace),
      version&&"v"+version,(doc?.final||doc?.confirmed===r.source)&&"확정본",doc?.newest===r.source&&"최신본"].filter(Boolean).join(" · ") : "";
    if (!(r.source.startsWith("D")&&r.location==="file") && "excerpt" in r && typeof r.excerpt === "string") {
      const range=/^(?:question|answer):(\d+)-(\d+)$/.exec(r.location);
      const where=range ? (Number(range[1])+1)+"~"+range[2]+"자" : sourceLocation(r.location);
      const position=[r.title,r.article,r.slideNumber ? "슬라이드 "+r.slideNumber : where].filter(Boolean).join(" · ");
      if (r.source.startsWith("C.")) {
        const published = r.updated && r.updated>0 ? "갱신 "+new Date(r.updated*1000).toLocaleDateString("ko-KR",{timeZone:"Asia/Seoul"}) : "";
        const metadata = ["S"+number,r.title,r.version && "버전 "+r.version,published].filter(Boolean).join(" · ");
        EV(metadata+"\n\n"+r.excerpt,r.source,r.location,r.slides,false,{url:sourceUrl(r.url)?.href,statistics:r.statistics});
      } else EV([label,position,cellText(r.location,r.excerpt)].filter(Boolean).join("\n\n"),r.source,r.location,r.slides,false,undefined,r);
      return;
    }
    if (r.source.startsWith("https://") || r.source.startsWith("http://")) {
      window.open(r.source, "_blank", "noopener,noreferrer");
      return;
    }
    if (r.source.startsWith("D")) {
      let start = first;
      while (true) {
        const {rows,total} = await req(
          "/files/" + r.source + "/passages?review_details=true&with_total=true&start=" + start,
        );
        if(request!==evidenceId.current)return;
        const matches =
          r.location === "file"
            ? rows
            : rows.filter((b: { loc: string }) => b.loc === r.location);
        if (matches.length) {
          EV([label,matches.map((b:{loc:string;body:string})=>r.location==="file" ? sourceLocation(b.loc)+" · "+cellText(b.loc,b.body) : cellText(b.loc,b.body)).join("\n"),
            r.title+" · "+sourceLocation(r.location)].filter(Boolean).join("\n\n"),r.source,r.location,r.slides,false,undefined,{
              reviewComments:matches.flatMap((b:ReviewEvidence)=>b.reviewComments??[]),
              reviewUnknown:matches.some((b:ReviewEvidence)=>b.reviewUnknown)
            });
          if(r.location==="file"){
            const a=sourceLocation(rows[0].loc),b=sourceLocation(rows[rows.length-1].loc);
            setReferencePage({turn,number,start,total,count:rows.length,range:a===b?a:a+" ~ "+b});
          }
          return;
        }
        if (rows.length < 100) break;
        start += 100;
      }
    } else if (r.source.startsWith("M")) {
      const m = mem.find((x) => x.id === r.source);
      if (m && m.kind!=="decision" && m.imported) {
        EV([m.source,memoryScope(m,me?.workspaces),m.body].join("\n\n"),m.source);
        return;
      }
      if (m) {
        EV((m.scope==="global"?"공통":m.scope||"해당 업무")+"\n"+m.body,m.source);
        return;
      }
    } else {
      const row = await req("/turns/" + r.source);
      if(request!==evidenceId.current)return;
      EV(r.location === "question" ? row.question : r.location === "answer" ? row.answer : row.question + "\n\n" + row.answer,r.source);
      return;
    }
    EV("현재 조회 가능한 본문이 없습니다.");
  }

  async function logout(){
    if(signingOut || !await work.departure())return;
    if (!hosted) {
      sessionStorage.removeItem("chatnext");
      location.reload();
      return;
    }
    await act(async () => {
      const archive=reader && demo?.accountLogin;
      if(!archive && !await flushPluginWork()&&!window.confirm("플러그인 변경을 계정에 저장하지 못했습니다. 로그아웃하면 이 탭의 임시저장이 삭제됩니다. 계속할까요?"))return;
      if(!archive){
        notifyLogout("galpi-logout-pending");
        // Remove the idle iframe before its protected requests lose access.
        flushSync(()=>setSigningOut(true));
        // Reuse the close started by departure or unmount, without letting a
        // slow editor prevent the account session from being revoked.
        if(work.frame)await Promise.race([
          work.frame.close(), new Promise(resolve=>window.setTimeout(resolve,1000))
        ]);
      }
      try {
        const result = archive
          ? await fetch("/api/demo/archive/lock", {method:"POST",redirect:"error"})
          : await fetch("/work/session", {method:"DELETE", headers:auth, redirect:"error"});
        if (!result.ok && result.status!==401) throw Error("로그아웃을 완료하지 못했습니다.");
        if(!archive){clearPluginWork();clearFormTab(demo?.workspace);}
        notifyLogout(archive ? "galpi-archive-lock" : "galpi-lock");
      } catch (err) {
        setSigningOut(false);
        throw err;
      } finally {
        if(!archive)notifyLogout("galpi-logout-pending",true);
      }
      draftStore.clear(); collectionDraft.file.save(); collectionDraft.mail.save();
      window.history.replaceState(null, "", "/");
      location.reload();
    });
  }
  function switchTheme(){
    localStorage.setItem("galpi-theme", dark ? "light" : "dark");
    setDark(!dark);
  }
  if(canRead&&!example)
    return <Assessment items={archiveItems} open={showExample} issue={archiveError||error} logout={logout}
      separate={demo?.accountLogin}/>;
  if (!demo || (!reader && !demo.enabled && session && !me))
    return <main className="loading" aria-busy={!error}><Brand size={38}/>
      <p role={error ? "alert" : "status"}>{error || `${SERVICE_NAME}를 준비하고 있습니다…`}</p>
      {error && <button className="secondary" onClick={() => location.reload()}>다시 연결</button>}
    </main>;
  if (hosted && demo.accountLogin && !reader && (gate || !me))
    return <AccountEntry idSignup={demo.idSignup} emailLogin={demo.emailLogin} initialEmail={demo.email} institution={demo.institutionLogin} previous={demo.previous} delivery={demo.delivery} initialError={archiveError}
      connected={async()=>{
        if (!(await configure()).workspace) throw Error();
        localStorage.setItem("galpi-lock", String(Date.now()));
      }}/>;
  if (gate || (!reader && !demo.enabled && !me))
    return <Entry archive={!!demo.archive} readerOnly={reader && demo.accountLogin} pending={archiveBusy || signingIn}
      error={gate ? archiveError : error.replace(/^Error: /,"")}
      submit={gate || hosted ? unlockArchive : code => { E(""); key(code); }}/>;

  function changeModel(next: string) {
    if (blocked || uploading || !info(next) || next === model) return;
    if (common && me?.commonModels?.includes(next)) return choose(next,true);
    if (!chat && !selected.length && !work.attached && storage !== next) {
      // Only a blank composer may change its default library.
      void navigate(async () => { await refresh(next); choose(next,true); });
    } else choose(next,true);
  }
  async function startChat(project?:{id:string;title:string;space?:string},task?:{space:string;note?:NoteTask},resumeStudio=false,starter?:{question:string;bundle:string}) {
    const question=starter?.question;
    const clearing=hosted && directChat && !chat && !acceptedChat && !demo?.enabled;
    const needsChoice=failedFiles.length>0 || selected.length>0 || selectedSources.length>0 || !!input.trim() || !!draftSkill;
    const other=draftStore.restore("");
    const hasDraft=!!other.text || !!other.context;
    if(question){
      if(((clearing&&(input||needsChoice))||(!clearing&&hasDraft))&&
          !confirm("새 대화에 작성 중인 글과 첨부 선택이 있습니다. 예시 질문으로 바꿀까요?"))return;
    }else if(((clearing && needsChoice) || (!clearing && (project || task) && hasDraft)) &&
        !confirm("작성 중인 글과 첨부, 스킬 선택을 지우고 새 대화를 시작할까요?"))return;
    if(!await (hosted && directChat ? work.leaveChat() : work.departure()))return;
    if (!leaveStream())return;
    showSettings(null);
    plugins.close();
    if (chat || acceptedChat) stashDraft();
    const draft=chat && !project && !task && !starter ? other : undefined;
    setWelcomeIndex(index=>(index+1)%welcomeMessages.length);
    setMobileOpen(false);
    Q("");
    E("");
    if (!demo!.enabled) {
      showExample(null);
      if (hosted) {
        // Create the next chat on send or when a document needs a stable ID.
        return navigate(async () => {
          const next=blankModel(draft?.context);
          const home=common && me?.commonModels?.includes(next)?storage:next;
          if(home!==storage)await refresh(home);
          if(!draft){work.restoreWriting(undefined);choose(next);}
          tools.clearSources();
          tools.resetAutoSources();
          selectSearch();
          setRestoredFiles([]);setLostSkill(false);
          if(clearing || question || task || project){
            setNeedsReview(undefined);
            receipt.clear();
            draftStore.discard("");
          }
          // Only keep the unsent draft's shortcuts when restoring that same draft.
          if(starter||!chat||project||task||resumeStudio||!draft?.text)
            bundleLink.begin(starter?.bundle,question);
          if(question){
            setChat(null);setWorkspace(sourceSpace);select([]);setFailedFiles([]);setNewProject(undefined);
            I(question);C(false);W(false);A(false);requestComposerFocus(true);return;
          }
          if(task){
            showSettings(null);setChat(null);setWorkspace(task.space);select([]);setFailedFiles([]);setNewProject(navigation.projects.find(f=>f.space===task.space)?.id);
            noteTask.current=task.note?{space:task.space,...task.note}:undefined;
            I(task.note?.prompt??"");C(false);W(false);A(false);requestComposerFocus(true);return;
          }
          if(draft)await restoreComposer("",draft,home,next);
          else {
            setWorkspace(project?.space??"");select([]);setFailedFiles([]);
            I("");C(false);W(false);A(false);
          }
          setChat(null);setNewProject(project?.id);
          if(resumeStudio)work.choose(work.trialOrigin?.chat===chat?.id?"studio":"skill");
          else requestComposerFocus(true);
        });
      }
      if (chat && !chat.head && !input && !selected.length) {
        inputEl.current?.focus();
        return;
      }
      return navigate(fresh).then(() => requestAnimationFrame(() => inputEl.current?.focus()));
    }
    showExample(null);
    setChat(null);
    I("");
    A(false);
    requestAnimationFrame(() => inputEl.current?.focus());
  }
  // Keep the current head (and send parent) intact when opening a distant
  // search result. Read just that turn, independently of history pagination.
  async function jumpToMatch(row:Chat, current:Chat){
    const turn=row.match?.turnId;
    if(!turn||current.id!==row.id)return;
    let extra:Turn|undefined;
    if(!current.turns.some(t=>t.id===turn)){
      const page:Chat=await req("/chats/"+row.id+"?limit=1&at="+encodeURIComponent(turn)+"&snapshot="+encodeURIComponent(current.head??""),"GET",undefined,row.storage);
      if(page.id!==current.id||page.head!==current.head||page.turns.length!==1||page.turns[0].id!==turn)
        throw Error("검색한 대화가 바뀌었습니다. 다시 검색해 주세요.");
      extra=page.turns[0];
    }
    setJump({chat:row.id,turn,extra,question:row.match?.kind==="question"});
  }
  async function openChat(row:Chat){
    showSettings(null);
    if(searchOpen) requestComposerFocus(!row.match?.turnId);
    Q("");setSearchOpen(false);setMobileOpen(false);
    if(row.id===(acceptedChat ?? chat?.id)){
      showExample(null);
      if(chat && row.match?.turnId)void navigate(()=>jumpToMatch(row,chat));
    }else if(await work.leaveChat() && leaveStream()){
      stashDraft();
      void navigate(async()=>jumpToMatch(row,await load(row.id,row.storage)));
    }
  }
  async function removeChat(row:Chat) {
    const current=chat?.id===row.id;
    if(!window.confirm(directChat?"이 대화를 휴지통으로 옮길까요? 7일 동안 복구할 수 있습니다.":"이 대화를 삭제할까요?"))return;
    if(current&&!await work.departure())return;
    void navigate(async()=>{
      await req("/chats/"+row.id,"DELETE",undefined,row.storage);
      draftStore.discard(row.id);
      bundleLink.forget(row.id);
      if(current){
        const blank=draftStore.restore("");
        const next=hosted?blankModel(blank.context):storage;
        const home=common && me?.commonModels?.includes(next)?storage:next;
        if(home!==storage)await refresh(home);
        await restoreComposer("",blank,home,next);
        setChat(null);
      }
      await syncList();
      if(directChat)await req("/memories").then(setMem);
    });
  }
  async function openTrash() {
    if(mobile)setMobileOpen(false);
    setTrashOpen(true);setTrashBusy(true);setTrashError("");
    try {setTrashRows(await chats("/trash") as TrashChat[]);}
    catch(e){setTrashError(String(e));}
    finally{setTrashBusy(false);}
  }
  async function restoreChat(row:TrashChat) {
    if(trashBusy)return;
    setTrashBusy(true);setTrashError("");
    try {
      await req("/chats/"+row.id+"/restore","POST",undefined,row.storage);
      setTrashRows(old=>old.filter(c=>c.id!==row.id));
      await syncList();await req("/memories").then(setMem);
    } catch(e){setTrashError(String(e));}
    finally{setTrashBusy(false);}
  }
  function permit(id: string, enabled: boolean) {
    return navigate(async () => {
      await work.changeFileAccess(()=>req("/files/" + id + "/permission", "PUT", {enabled}));
      await refresh();
    });
  }
  // Read-only evaluation pages can be unlocked without a personal model catalog.
  const currentModel = hosted ? info(model)?.name ?? "" : modelName(me?.provider);
  const supportsWeb = hosted ? !!info(model)?.web : me?.provider === "openai/gpt-6-luna";
  const label = example
    ? sections.find(([k]) => groupOf(example) === k)?.[1].split(" · ")[0] ?? "예시 대화"
    : currentModel;
  // Sidebar membership and the scope sent to the model are independent.
  const assignedProject=chat ? list.find(c=>c.id===chat.id)?.project : newProject;
  const homeProject=!example && assignedProject ? navigation.projects.find(p=>p.id===assignedProject) : undefined;
  const searchProjects=new Map(navigation.projects.map(project=>[project.id,project]));
  const scopeLabel=(id:string)=>{
    const folder=searchProjects.get(id);
    return folder?.space ? workspaceTitle(me?.workspaces,folder.space) : folder?.title || (id?"업무공간":"기본 대화");
  };
  const matches=searchOpen&&found?searchableChats(found,pendingLabels):undefined;
  const searchScopes=Array.from(new Set((matches??[]).map(row=>row.project??"")));
  if(searchFilter!==null&&!searchScopes.includes(searchFilter))searchScopes.push(searchFilter);
  const results=matches?.filter(row=>searchFilter===null||(row.project??"")===searchFilter);
  const recentSearch=searchOpen&&!query?searchableChats(list,pendingLabels).sort((a,b)=>(b.updated??0)-(a.updated??0)):[];
  const searchSpace=chat?.head ? chatScope ?? "" : workspace.trim();
  const activeSpaces=me?.workspaces?.filter(space=>space.discoverable)??[];
  const searchLabel=searchSpace ? workspaceTitle(me?.workspaces,searchSpace) :
    !me?.personalize||threadOnly||sourceLimit||!activeSpaces.length ? "기본" :
    activeSpaces.length===1 ? workspaceTitle(activeSpaces,activeSpaces[0].name) : activeSpaces.length+"개 공간";
  const editorPlace=work.editor && work.editor.chat===chat?.id && work.editor.name
    ? work.editor.draftLocation?.place : undefined;
  const restrictTo=homeProject?.space || editorPlace;
  const allowChatOnly=hosted && directChat && !studio;
  const showScope=!offline && !example && !web && !studio && !!(allowChatOnly||canConsult||searchSpace||restrictTo||editorPlace!==undefined||me?.workspaces?.length);
  const viewingImports=importsOnly&&importedMemories.length>0;
  const filteredMemories=settings==="memories"?mem.filter((m):m is Memory=>m.kind!=="decision")
    .filter(m=>!viewingImports||m.imported)
    .filter(m=>!memoryType||(viewingImports?String(m.imported?.section):m.kind)===memoryType)
    .filter(m=>[m.body,...(m.imported?[m.source,memoryScope(m,me?.workspaces)]:[])]
      .some(value=>value.toLowerCase().includes(memoryQuery.trim().toLowerCase()))):[];
  const memoryGroups=viewingImports?[
    {name:"기본으로 참고",entries:filteredMemories.filter(m=>m.active&&m.imported?.usage==="default")},
    {name:"관련 질문만",entries:filteredMemories.filter(m=>m.active&&m.imported?.usage==="related")},
    {name:"사용 중지",entries:filteredMemories.filter(m=>!m.active)},
  ]:[{name:"",entries:filteredMemories}];
  function viewMemories(imported:boolean) {
    showImportsOnly(imported);filterMemory("");classifyMemory("");
  }
  const automaticSearch=!!me?.personalize&&!threadOnly;
  const scopeHelp=sourceLimit ? "이번 질문에서는 업무공간을 자동 검색하지 않습니다." :
    !automaticSearch ? "업무공간 자동 검색이 꺼져 있습니다. 필요한 파일은 ＋에서 첨부하세요." :
    searchSpace ? "선택한 업무공간에서 AI 사용이 허용된 자료를 검색합니다." :
    "미분류와 기본 대화에서 검색을 허용한 업무공간을 살펴봅니다.";
  function updateScope(change:()=>Promise<void>){
    if(scopeSaving)return;
    setScopeSaving(true);
    void act(change).finally(()=>setScopeSaving(false));
  }
  const workspaceControl=<ChatScope spaces={me?.workspaces??[]} current={searchSpace}
    disabled={blocked||scopeSaving} automatic={automaticSearch&&!sourceLimit}
    locked={!!(chat?.head&&work.editor)} help={scopeHelp}
    clear={()=>{
      if(chat?.head)return updateScope(async()=>{
        await req("/chats/"+chat.id+"/workspace","PUT",{workspace:"",previous:searchSpace,head:chat.head});
        const result:Chat=await req(recentChatPath(chat.id));
        setChat(old=>old?.id===chat.id&&old.head===chat.head?result:old);
      });
      borrowed.current=null;setWorkspace("");
    }}
    toggle={(name,enabled,descendants)=>updateScope(async()=>{
      const save=()=>req("/workspaces/discovery","PUT",{workspace:name,enabled,descendants});
      const spaces:Space[]=await (enabled?save():work.changeFileAccess(save));
      setMe(old=>old&&old.workspaces===me?.workspaces?{...old,workspaces:spaces}:old);
      notifyLibraryChanged();
    })}/>;
  const scopeControl=me?.workspaces && !web && !studio && <details className="file-options scope-options" key={(chat?.id??"new")+":"+searchSpace}>
    <summary title={scopeHelp}>AI 검색 범위 · {searchLabel}{!automaticSearch && " · 업무공간 자동 검색 꺼짐"}</summary>
    <div className="scope-workspace">{workspaceControl}</div>
  </details>;
  const scopeActions=<SearchScope key={chat?.id??"new"} disabled={blocked||scopeSaving}
    label={searchLabel} automatic={automaticSearch} count={selectedSources.length}
    sources={canConsult&&!sourceLimit?tools.automatic:undefined}>
    {workspaceControl}
  </SearchScope>;
  const showHistory = history && !threadOnly && !directChat;
  const bottomScope=directChat && showScope;
  const enabledOptions = !!(showHistory || web || correction || (showScope&&!bottomScope) || sourceLimit || (canOfferWeb && webFirst));
  const blockedWeb = work.attached || !!chat?.head || !!selected.length || showHistory || !supportsWeb;
  const notice = !settings && !work.visible && !error && work.editor?.saveError ?
    <div className="error-banner" role="alert"><span>{work.editor.saveError}</span>
      <button className="secondary" onClick={work.toggle}>문서로 이동</button>
    </div> : error && <div className="error-banner" role="alert">
    <span>{error.replace(/^Error: /,"")}</span>
    <button className="icon-btn" aria-label="알림 닫기" onClick={() => E("")}><Icon name="cross" size={17}/></button>
  </div>;
  const distantHit=jump?.extra&&jump.chat===chat?.id&&!example&&chat.has_older&&!chat.turns.some(t=>t.id===jump.turn)?jump.extra:undefined;
  const toggleList = <button ref={sidebarButton} className="icon-btn list-open"
      aria-label="대화 목록" title="대화 목록" aria-controls="chat-sidebar" aria-expanded={sidebar}
      onClick={() => { if (mobile) setMobileOpen(true); else setCollapsed(false); }}><Icon name="panel" size={21}/></button>;
  const docked=settings==="library"&&!picking&&!mobile;
  const toolPage=tools.marketPage?"market":!mobile&&directory?(
    collections===true?"collections":!collections&&form&&form.account===demo.workspace&&!form.guest&&!form.invitation?"forms":undefined
  ):undefined;
  // Cover the work panes without unmounting the editor or changing its split/fold state.
  // Opening a different document still goes through the editor's normal departure checks.
  const browsing=docked||!!toolPage;
  function switchPage(next:()=>void){
    if(toolPage==="forms"||toolPage==="collections"){pageLeave.current?.(next);return;}
    if(toolPage==="market")tools.leaveMarket();
    next();
  }
  function openHub(space?:string,all=false){
    setHubMode(all?"spaces":space?"space":"recent");
    setHubSpace(space??"");
    filters.current={...filters.current,query:"",latest:false,space,view:undefined};
    reopenHub(n=>n+1);openSettings("library");
  }
  const startWeekly=directory&&pins.includes("weekly-report")?()=>{
    setMobileOpen(false);showSettings(null);showCollections("weekly");
  }:undefined;
  return <div className={browsing?"shell browsing":demo.enabled ? "shell preview" : work.solo ? "shell with-document document-only" : work.visible ? "shell with-document" : "shell"}>
    {hosted&&directChat&&!demo.enabled&&<WorkHistory
      active={!!(practice||settings||form||collections||tools.marketOpen||work.visible||searchOpen||work.chooser)}
      leave={()=>{
        if(toolPage){switchPage(()=>{});return;}
        if(docked){setSharedVersion(undefined);setTeamView(false);showSettings(null);return;}
        if(work.visible){
          if(work.shared)void work.leaveTeam();
          else void work.departure();
        }
      }}/>}
    {hosted && directChat && !demo.enabled && !studio && !browsing && !work.visible && !settings && !(mobile&&sidebar) &&
      <HomeShortcut ready={empty && !!me && !signingIn && !navigating}/>}
    {mobile && sidebar && <div className="scrim" onClick={closeSidebar}/>}
    {practice&&practice===demo.workspace&&me?.experience!==undefined&&<Experience request={req}
      sample={i=>fetch(apiRoot+"/experience/sample/"+i,{headers:auth,signal:AbortSignal.timeout(15000)})}
      close={()=>showPractice(undefined)} changed={installed=>setMe(old=>old&&{...old,experience:installed})}/>}
    {sidebar && <Sidebar experience={me?.experience?()=>switchPage(startPractice):undefined} shortcuts={()=>showShortcuts(true)} draftLabels={pendingLabels}
      toolPage={toolPage}
      returnEditor={browsing&&work.visible?()=>switchPage(()=>showSettings(null)):undefined}
      market={canConsult?()=>{if(toolPage!=="market")switchPage(()=>{setMobileOpen(false);showSettings(null);tools.openMarket();});}:undefined}
      documents={documents} visit={(doc,pin)=>{if(pin!==undefined)return visitDocument(doc,pin);switchPage(()=>{showSettings(null);void visitDocument(doc);});}}

      forms={directory&&pins.includes("form-fill")?()=>{if(toolPage!=="forms")switchPage(()=>openForm());}:undefined}
      collections={pins.includes("collection")&&openCollections?()=>{if(toolPage!=="collections")switchPage(openCollections);}:undefined}
      weekly={startWeekly?()=>switchPage(startWeekly):undefined}
      works={openWorks?()=>openWorks({feature:""},selected):undefined}
      editDocument={work.enabled&&!work.blocked&&!web?()=>switchPage(()=>{setMobileOpen(false);showSettings(null);work.choose("open");}):undefined}
      coauthor={teams?.openPanel?()=>switchPage(()=>{setMobileOpen(false);showSettings(null);showCoauthor(true);}):undefined}
      demo={demo} me={me} list={list} activeSpace={docked?hubSpace:undefined} visible={browsing||studio?undefined:acceptedChat ?? visible?.id} navigationBlocked={navigationBlocked} blocked={blocked || sidebarBusy} listBusy={sidebarBusy} listError={sidebarError}
      archive={archiveItems} logout={()=>switchPage(logout)} search={()=>switchPage(()=>setSearchOpen(true))}
      navigation={navigation} more={moreChats} listState={listState} reload={fetchList}
      change={change=>void changeSidebar(change)} remove={removeChat}
      dark={dark} theme={switchTheme}
      unlock={returnToEntry}
      lock={() => navigate(async () => {
        await req("/demo/archive/lock", "POST");
        returnToEntry();
      })}
      show={async item => { if (await work.departure()) showExample(item); }}
      receivedShares={invitations.received} spaceDrop={spaceDrop} openSpace={space=>switchPage(()=>openHub(space))} allSpaces={()=>switchPage(()=>openHub(undefined,true))} libraryActive={docked&&!hubSpace&&hubMode!=="spaces"}
      load={chat=>switchPage(()=>void openChat(chat))} start={project=>switchPage(()=>void startChat(project))}
      settings={(page,invites)=>switchPage(()=>page==="library"&&!invites?openHub():openSettings(page,invites))}
      close={closeSidebar} trash={directChat?()=>switchPage(openTrash):undefined}
      mobile={mobile}
    />}
    {alerts.open&&teams&&<AlertCenter tasks={tasks} busy={navigationBlocked}
      openTask={task=>{alerts.show(false);openChat(task);}}
      markTask={async task=>{
        await req("/runs/"+task.head+"/seen","POST",undefined,task.storage);
        setNavigation(old=>({...old,activity:old.activity?.filter(t=>t.head!==task.head)}));
      }} alerts={alerts} invitations={invitations.count} client={teams} openTeam={link=>{
      alerts.show(false);openSettings("library",true);setSharedVersion(link);
    }}/>}
    <div className="work-panes" inert={browsing}>
    <main id="chat-workspace" tabIndex={-1} className={"workspace" + (empty ? " landing" : "")} inert={mobile && sidebar}
      aria-hidden={mobile && sidebar ? true : undefined}>
      <header className="topbar">
        {reader ? <button className="to-summary" onClick={()=>showExample(null)}>← {example?.kind==="reference"?"정답지 대화":"답변 비교"}</button> : (!sidebar || mobile) && toggleList}
        {!reader && !sidebar && !empty && <button className="icon-btn quick-new" title="새 대화" aria-label="새 대화 시작" disabled={navigationBlocked} onClick={()=>startChat()}><Icon name="compose"/></button>}
        <div className="page-title">
          {homeProject && <small className="chat-membership" title={homeProject.title}>업무공간{!empty && " · "+homeProject.title}</small>}
          <span title={example ? exampleTitle(example) : empty ? homeProject?.title : visible?.title}>{example ? exampleTitle(example) : empty ? homeProject?.title ?? (mobile || !sidebar ? <ServiceLabel/> : "새 대화") : visible?.title || "새 대화"}</span>
          {demo.enabled && empty && <small className="preview-tag">체험판</small>}
        </div>
        {example && example.turns.length > 1 && <select className="turn-picker" aria-label="대화 턴으로 이동" key={example.id}
          defaultValue="" onChange={e => document.getElementById(e.target.value)?.scrollIntoView({block: "start"})}>
          <option value="" disabled>질문 이동</option>
          {example.turns.map((t,i) => <option key={t.id} value={t.id}>{i + 1}. {t.question.split("\n")[0].slice(0,72)}</option>)}
        </select>}
        <div className="top-actions">
          {!browsing&&alerts.button}
          {!!linkedFiles?.length&&<LinkedFiles key={focusChat} files={linkedFiles} blocked={navigationBlocked}
            open={d=>void visitDocument({...d,chat:focusChat})}/>}

          {work.enabled && !work.visible && <button className="icon-btn editor-toggle" disabled={blocked||web||work.starting}
            aria-expanded={false} onClick={work.toggle} aria-label="온편집 열기" data-hint="온편집(웹 한글 편집기) 열기">
            {work.starting ? <span className="action-toast document-opening" role="status">온편집에서 문서를 여는 중…</span> :
              <Icon name="editor" size={22}/>}
            {!work.starting &&
              <span className="first-editor-label">온편집 열기</span>}
            {work.editor?.unsaved&&!work.editor.unchanged&&<i/>}
          </button>}
        </div>
      </header>
      {!empty && <div className="reader">
        <section className="transcript" aria-label="대화 내용" ref={transcript} tabIndex={0}
          onScroll={e => {
            const el = e.currentTarget;
            stick.current = el.scrollHeight - el.scrollTop - el.clientHeight <= 48;
            setShowDown(!stick.current && !example);
            if(!example && !distantHit && el.scrollTop<160 && !stick.current)void loadOlder();
          }}>
          <div className="column">
            {!example&&!distantHit&&chat?.has_older&&<div className="older-history"><button className="secondary" disabled={loadingOlder||blocked} onClick={()=>void loadOlder()}>
              {loadingOlder?"이전 대화 불러오는 중…":"이전 대화 더 보기"}</button></div>}
            {example && <div className="example-intro">
              <span className="badge"><Icon name="book" size={15}/>{example.kind ? "보관 대화" : "예시 대화"} · 읽기 전용</span>
              <p>{example.kind ? example.subtitle?.replace(/\bLuna XHigh\b/g,"GPT-6 Luna") : "합성 자료를 사용한 실제 GPT-6 Luna 대화"}</p>
              {example.documents?.map(doc =>
                <button className="document" key={doc.name} onClick={() => EV(doc.name + "\n\n" + doc.text)}>
                  <Icon name="file" size={16}/>{doc.name} · 원문 보기
                </button>)}
            </div>}
            {savedTurns && <Transcript works={openWorks} collectionCards={collectionCards} spotlight={distantHit} gap={distantHit&&<div className="search-gap">
                <button className="secondary" disabled={loadingOlder||blocked} onClick={()=>void loadOlder()}>이전 대화 더 보기</button>
                <button onClick={()=>{setJump(undefined);goToEnd();}}>최신으로 이동</button>
              </div>} noteReview={noteReview} noteClient={!example&&!studio?teams:undefined} turns={savedTurns} files={filesById}
              label={label}
              readOnly={!!example} studio={studio} offline={offline} archiveFiles={example?.kind==="reference"}
              copied={copied} blocked={blocked || !!backgroundTurn} web={web}
              documents={work.enabled && !example ? documentActions : undefined}
              personal={directChat && !example && !studio && !threadOnly}
              importLabels={me?.personalize?importLabels:undefined}
              memories={imported=>{
                viewMemories(!!imported);openSettings("memories");
                if(imported)requestAnimationFrame(()=>document.getElementById("memory-query")?.focus());
              }}
              download={(d,archive)=>act(()=>fileDownload(d, archive))}
              source={(t,i)=>{
                const r = t.refs[i];
                if (example) EV(r.title + " · " + r.location + "\n\n" + (r.excerpt || ""));
                else void see(t.id,i+1);
              }}
              showText={body=>EV(body,undefined,"",undefined,true)}
              restoreDraft={restoreDraft}
              save={(answer,name="답변.md")=>saveBlob(new Blob([answer], {type:"text/markdown;charset=utf-8"}), name)}
              copy={(id,answer,report)=>act(async()=>{
                if(report)await copyReport(answer);
                else await navigator.clipboard.writeText(answer);
                setCopied({id,report:!!report});
              })}
              repeat={(t,regen)=>{
                const retryWorking = work.intent==="working" && !work.stale && !work.editor?.pin &&
                  t.receipts?.some(r=>r.documentMode==="working");
                if(work.attached && !retryWorking) E(work.writing ? "입력창의 작성 스킬을 해제한 뒤 다시 시도하세요." :
                  work.editor?.pin || work.stale ? "입력창의 선택 영역을 해제한 뒤 다시 시도하세요." : "입력창의 문서 연결을 해제한 뒤 다시 시도하세요.");
                else void act(()=>repeatQuestion(t,regen));
              }}/>}
            {busy && (joined || !rid || chat?.head !== rid) && <article>
              <div className="from-user"><Question text={pending}/></div>
              <div className="author"><Brand size={22}/>{SERVICE_SHORT_NAME}
                <Progress start={startedAt} background={directChat&&streaming} step={live && progress==="답변 작성 중" ? "답변 수신 중" : progress}/>
                {directChat && !acceptedChat && !rid && <small>접수 확인 전입니다. 접수 후 중지할 수 있습니다.</small>}
              </div>
              <Body text={live}/>
            </article>}
            {plugins.active && <PluginCard key={plugins.active.run} app={plugins.active} close={plugins.close} expired={plugins.expired}
              context={{auth:work.auth,account:demo.workspace!,chat,model,modelName:currentModel,workspace:sourceSpace,
                files:selected.flatMap(id=>filesById.get(id)??[]),blocked:blocked||!!uploading,
                propose:work.pluginDocument,
                compose:text=>{const next=input?input+"\n\n"+text:text;
                  I(next);requestComposerFocus(true);}
              }}/>}
          </div>
        </section>
        {showDown && !example && <button className="to-end icon-btn" onClick={goToEnd} title="맨 아래로" aria-label="맨 아래로">
          <Icon name="bottom" size={18}/>
        </button>}
      </div>}
      {example ? <div className="example-footer column">
        {!settings && notice}
        {reader ? <a className="to-summary" href="/model-assessment/">모델 종합평가로 돌아가기</a>:
          <button className="primary" onClick={()=>startChat()}><Icon name="compose" size={17}/>새 대화 시작</button>}
      </div> : studio ? <div className="example-footer column">
        {!settings && notice}
        <div className="studio-buttons">
          <button className="secondary" disabled={navigationBlocked} onClick={()=>startChat()}><Icon name="compose" size={17}/>새 대화</button>
          <button className="primary" disabled={blocked} aria-haspopup="dialog" onClick={()=>void startChat(undefined,undefined,true)}><Icon name="book" size={17}/>스킬 만들기</button>
        </div>
      </div> : <div className="composer-area">
        {hosted&&me&&demo.workspace&&!demo.enabled&&demo.showPrivacyNotice&&
          <div className="privacy-first" role="status">
            <span>{offline?"문서 전용으로 이용 중입니다. 내부 AI 연결 전에는 자동 기억을 생성하지 않습니다. 개인화 설정은 프로필에서 확인하세요.":
              `AI 모델 개선 참여가 ${demo?.modelImprovement===false?"꺼져":"켜져"} 있습니다. 기억 활용과 모델 개선 참여는 프로필 › 개인화에서 변경할 수 있습니다.`}</span>
            <button disabled={noticeBusy} onClick={async()=>{
              setNoticeBusy(true);
              try {
                const res=await fetch("/work/privacy-notice",{method:"PUT",headers:auth,redirect:"error"});
                if(res.status!==204)throw Error();
                setDemo(prev=>prev&&prev.workspace===demo.workspace?{...prev,showPrivacyNotice:false}:prev);
              } catch { E("안내 확인을 저장하지 못했습니다. 다시 시도해 주세요."); }
              finally { setNoticeBusy(false); }
            }}>확인</button>
          </div>}
        {copied&&createPortal(<div role="status" className="action-toast copy-toast"><Icon name="check" size={18}/>복사됨</div>,document.body)}
        <div className="column">
          {empty && <div className="welcome">
            <WelcomeBook/>
            <h1>{offline?"문서를 열거나 새로 작성하세요":welcomeMessages[welcomeIndex]}</h1>
            {resumeQuestion && <button className="secondary resume-recent" disabled={navigationBlocked}
              onClick={()=>void openChat(resumeQuestion)}>
              작성 중인 질문 이어쓰기 · {otherDraftLabels.get(resumeQuestion.id)}
            </button>}
            {work.recent && <button className="secondary resume-recent resume-document" disabled={blocked} onClick={()=>{
              const item=work.recent;
              if(item)void work.openWorkspace({id:item.source??item.slot,name:item.name,resume:item},item.chat);
            }}>
              <span className="draft-tag">임시본</span>
              <b title={work.recent.originalName||work.recent.name}>{work.recent.originalName?"개인 복구 · "+work.recent.originalName:work.recent.name}</b>
              <span>이어서 편집 <Icon name="right" size={16}/></span>
            </button>}
          </div>}
          {!settings && notice}
          {tools.shortcuts}
          <div className={"composer" + (dropping ? " drag-over" : "")}
            onDragOver={e => {
              if (!e.dataTransfer.types.includes("Files")) return;
              e.preventDefault();
              const allow = !demo.enabled && !web && !blocked && !!me;
              e.dataTransfer.dropEffect = allow ? "copy" : "none";
              setDropping(allow);
            }}
            onDragLeave={e => {
              if (!(e.relatedTarget instanceof Node) || !e.currentTarget.contains(e.relatedTarget)) setDropping(false);
            }}
            onDrop={e => {
              setDropping(false);
              if (!e.dataTransfer.types.includes("Files")) return;
              e.preventDefault();
              const files = Array.from(e.dataTransfer.files);
              if (!demo.enabled && !web && !blocked && me && files.length) navigate(() => uploadBatch(files));
            }}>
            {dropping && <div className="drop-hint"><Icon name="clip"/>여기에 놓아 첨부하세요</div>}
              {storageFailed&&<small className="sheet-notice" role="alert">이 탭에 초안을 저장하지 못했습니다. 새로고침 전에 글을 복사하고 첨부한 파일과 버전을 확인하세요.</small>}
              {needsReview&&<div role="alert" className="compose-help">
                {needsReview==="selection"?"이전 문서 선택은 복원되지 않습니다. 문서와 선택 범위를 다시 확인하세요.":
                  needsReview==="source"?"자료원 연결을 다시 확인하세요.":"초안의 첨부와 스킬을 복구하지 못했습니다. 다시 선택하세요."}
                <button type="button" onClick={()=>setNeedsReview(undefined)}>현재 선택으로 계속</button>
              </div>}
              {lostSkill&&<div role="alert" className="compose-help">초안의 스킬을 확인할 수 없습니다. 스킬을 다시 선택하세요.
                <button type="button" onClick={()=>setLostSkill(false)}>자동으로 전환</button></div>}
              {rewrite && rewrite.id===chat?.id && <div className="sheet-notice">질문 다시 쓰기 · 보내면 기존 대화에 새 질문으로 추가됩니다.
                <button type="button" disabled={blocked} onClick={async()=>{
                  if(!confirm("다시 쓰던 내용과 첨부를 취소하고 이전 초안으로 돌아갈까요?"))return;
                  void navigate(async()=>{
                    setRewrite(undefined);
                    I(rewrite.text);
                    tools.clearSources();
                    await restoreChoices(rewrite.context);
                    requestComposerFocus(true);
                  });
                }}>다시 쓰기 취소</button></div>}
              {removed && !outgoing.includes(removed.id) && <small role="status" className="sheet-notice">{exclusionNotice(removed,references)}</small>}
              {editing && !!different.length && <small className="edition-contrast">
                편집 대상 v{editing.version}{work.editor?.unsaved?" 기준":""} · 참고용 첨부 {different.map(f=>"v"+f.version).join(", ")}
              </small>}
              {checkingFiles && <small role="status">첨부 버전과 권한 확인 중…</small>}
              {(!!outgoing.length || uploading || !!failedFiles.length) && <div ref={uploadList} className="uploads" aria-label="선택한 첨부 자료">
              {outgoing.map((id,index) => {
                const d = filesById.get(id);
                const previous=restoredById.get(id);
                const label=previous??d;
                const mismatch=previous && (!d || previous.version!==d.version);
                const extraction = d && fileStatus(d);
                return <div className="upload" key={id}>
                  <Icon name="file" size={18}/>
                  {mismatch ? <span className="failed" title={previous.name}>{previous.name} · v{previous.version}</span> : d ? <>
                    <div className="attachment-caption">
                      <div><span title={d.name}>{d.name}</span><b>{d.newest&&d.newest!==d.id?"이전 버전 ":""}v{d.version}</b></div>
                      <small>{id===linked?"작성 자료":"참고용 첨부"} · {workspaceTitle(me?.workspaces,d.workspace)}</small>
                      {extraction && <small className={"state " + extraction.state}>{extraction.label}</small>}
                      {extraction?.detail && <details open={d.status==="failed"}>
                        <summary><span aria-hidden="true">⚠ </span>원본 확인 필요</summary>
                        <small>{extraction.detail}</small>
                      </details>}
                    </div>
                    {directChat ? unavailable(id) && !scopeIssue(d) &&
                      <button className="needs-approval" disabled={blocked} onClick={() => showSettings("library")}>
                        사용 차단됨
                      </button> : <label className={d.approved ? "" : "needs-approval"}>
                      <input type="checkbox" checked={!!d.approved} disabled={blocked}
                        onChange={e => permit(id, e.target.checked)} aria-label="이 자료 모델 전송 허용"/>
                      전송 허용
                    </label>}
                  </> : <span>자료를 불러올 수 없습니다.</span>}
                  <button className="icon-btn remove-attachment" aria-label={label?label.name+" v"+label.version+" 제외":"첨부 "+(index+1)+" 제외"} title="첨부에서 제외" disabled={blocked}
                    onClick={() => { if (id===linked) work.unpin(); select(selected.filter(k => k !== id));
                      if(previous)setRestoredFiles(old=>old.filter(f=>f.id!==id));
                      setRemoved(mismatch?undefined:d);
                      requestAnimationFrame(()=>{
                        const remaining=uploadList.current?.querySelectorAll<HTMLButtonElement>(".remove-attachment");
                        (remaining?.[index]??remaining?.[index-1]??inputEl.current)?.focus();
                      }); }}>
                    <Icon name="cross" size={17}/></button>
                </div>;
              })}
              {comparing && !!input.trim() && <small className="sheet-notice">같은 문서의 버전별 변경점과 수치를 비교할 수 있습니다.</small>}
              {comparing && !input.trim() && <button type="button" className="secondary" disabled={blocked||awaitingPermission} onClick={()=>{
                const prompt="첨부한 버전을 비교해 변경된 내용과 수치를 표로 정리해 줘.";
                I(prompt);requestComposerFocus(true);
              }}>버전별 변경점 비교</button>}
              {!comparing && work.enabled && work.canPick && work.writingFiles.files.filter(f=>/\.hwpx$/i.test(f.name)).length>=2 &&
                <button type="button" className="secondary" disabled={blocked} onClick={()=>work.choose("weekly")}>파일 합치기</button>}
              {uploading && <span role="status">자료 등록 중 · {transfers.filter(f=>f.id || f.error).length}/{transfers.length}</span>}
              {transfers.map((item,i)=>item.progress!==undefined &&
                <div className="upload" key={i}><span>{item.file.name}</span>
                  <small>{item.progress===100 ? "본문 처리 중" : item.progress+"%"}</small></div>)}
              {!!failedFiles.length && <small className="sheet-notice" role="alert">첨부하지 못한 파일을 다시 선택하거나 제외한 뒤 전송하세요.</small>}
              {failedFiles.map((item,i)=><div className="upload" key={"failed-"+i}>
                <span className="failed" title={item.name}>{item.name} · {item.error||"다시 선택 필요"}</span>
                {item.file?<button type="button" disabled={blocked || web} aria-description={item.name} onClick={()=>{
                  const file=item.file;
                  if(file)void navigate(()=>uploadBatch([file],item));
                }}>다시 시도</button>:<><button type="button" disabled={blocked || web} aria-label={item.name+" 다시 선택"}
                  onClick={e=>e.currentTarget.parentElement?.querySelector("input")?.click()}>다시 선택</button>
                  <input hidden type="file" aria-label={item.name+" 첨부 다시 선택"} onChange={e=>{
                    const file=e.currentTarget.files?.[0];
                    e.currentTarget.value="";
                    if(file)void navigate(()=>uploadBatch([file],item));
                  }}/>
                </>}
                <button type="button" className="icon-btn" aria-label={item.name+" 실패한 첨부 제외"} disabled={blocked}
                  onClick={()=>dismissFailure(item)}><Icon name="cross" size={17}/></button>
              </div>)}
            </div>}
            {!checkingFiles && directChat && outgoing.filter(unavailable).map(id=>{
              const doc=filesById.get(id),file=restoredById.get(id)??doc;
              return <small className="sheet-notice" role="alert" key={id}>
                {file?file.name+" v"+file.version:"첨부 파일"} · {draftFileIssue(doc,restoredById.get(id),directChat,scopeIssue)}
              </small>;
            })}
            {common&&!checkingFiles&&selected.some(id=>restoredById.has(id)&&unavailable(id))&&
              <button type="button" className="secondary" disabled={blocked} onClick={()=>{
                setCheckingFiles(true);retryLookup(n=>n+1);
              }}>첨부 버전·권한 다시 확인</button>}
            {work.enabled&&<SelectionCard d={work} disabled={blocked} settings={()=>showSettings("library")}/>}
            {tools.sources}
            {enabledOptions && <div className="active-tools" role="group" aria-label="적용 중인 도구">
              {showHistory && <button disabled={blocked} aria-label="과거 대화 검색 끄기" onClick={() => {H(false); }}>과거 대화 검색<Icon name="cross" size={14}/></button>}
              {sourceLimit && <button disabled={blocked} aria-label="자료 범위 제한 해제" onClick={()=>selectSearch()}>
                이 대화만<Icon name="cross" size={14}/></button>}
              {webFirst && <button disabled={blocked} aria-label="웹 검색 우선 해제" onClick={()=>selectSearch()}>웹 검색 우선<Icon name="cross" size={14}/></button>}
              {web && <button disabled={blocked} aria-label="공개 웹 검색 끄기" onClick={() => W(false)}>공개 웹 검색<Icon name="cross" size={14}/></button>}
              {correction && <button disabled={blocked} aria-label="정정 모드 끄기" onClick={() => C(false)}>정정·맥락 재구성<Icon name="cross" size={14}/></button>}
              {showScope && !bottomScope && scopeActions}
            </div>}
            {summaryMissing && <small role="alert">빠진 문서를 다시 첨부하거나 파일 합치기에서 요약을 다시 요청하세요.</small>}
            {recovered===(activeChat??"") && input && <small className="sheet-notice" role="status">보내지 않은 글을 복구했습니다.</small>}
            {plugins.menu}
            {plugins.pending && <small role="status">플러그인을 여는 중입니다…</small>}
            {slash.menu}
            {offline && <div className="compose-help" role="status">{OFFLINE_NOTICE}</div>}
            <textarea id="chat-message" disabled={!me || navigating || signingIn || (busy ? !acceptedChat : work.blocked)} ref={connectComposer} aria-label="메시지" rows={1} {...slash.aria}
              value={busy && !acceptedChat ? "" : input} onChange={e => {
                bundleLink.edited(e.target.value);
                setRecovered(undefined);
                setHint(undefined);
                slash.update(e.target.value);
              }}
              placeholder={offline ? "질문을 미리 작성할 수 있습니다" : busy && !acceptedChat ? "질문 전송 중…" : busy || backgroundTurn ? "답변 작성 중 · 다음 질문을 입력하세요" : work.automatic ?
                  work.automatic.canEdit?"선택한 글에 대해 질문하거나 수정을 요청하세요":"선택한 글에 대해 질문하세요" :
                  (work.shared?.pin ?? work.editor?.pin)?.mode==="edit" ? "이 부분을 어떻게 바꿀까요?" :
                (work.shared?.pin ?? work.editor?.pin)?.mode==="ask" ? "선택한 부분에서 무엇이 궁금하세요?" :
                work.writing ? "이번에 작성할 범위와 자료를 알려주세요" :
                work.intent==="report" ? "어떤 공공보고서를 만들까요?" : work.intent==="compose" ? "어떤 한글 문서를 만들까요?" :
                work.visible && work.editor && !work.editor.source && !work.editor.sourceTurn ? "문서 작성을 요청하거나 편집할 내용을 선택하세요" :
                empty ? "무엇을 물어보고 싶으세요?" : "이어서 질문하세요"}
              maxLength={demo.enabled ? 8000 : undefined}
              onKeyDown={e => {
                if (e.nativeEvent.isComposing || e.keyCode === 229 || plugins.key(e) || slash.key(e) || e.key !== "Enter" || e.shiftKey || e.altKey) return;
                if (!e.ctrlKey && !e.metaKey && window.matchMedia("(pointer: coarse)").matches) return;
                if (offline || awaitingPermission) { e.preventDefault(); return; }
                if (canSend && !e.repeat) {e.preventDefault();send();}
              }}
            />
            {!demo.enabled && messageLength>=10000 && <small className="message-count" role={tooLong?"alert":undefined}>
              {tooLong?(messageLength-messageLimit).toLocaleString("ko-KR")+"자를 줄여 주세요":
                messageLength.toLocaleString("ko-KR")+(messageLength>=messageLimit*0.8?" / "+messageLimit.toLocaleString("ko-KR"):"")+"자"}
            </small>}
            {directChat && common && !web && !busy && !outgoing.length && (!me?.personalize || threadOnly) &&
              /\.(?:hwpx?|pdf|docx?|xlsx?|pptx?|csv|txt|md)(?![a-z0-9_])/i.test(input) &&
              !(hint && hint.text===input && hint.chat===chat?.id) &&
              <div className="compose-help" role="status">이 대화에서는 업무공간 파일을 자동 검색하지 않습니다.
                <button disabled={blocked} onClick={()=>openSettings("library",false,true)}>문서함에서 선택</button>
              </div>}
            {hint && hint.text===input && hint.chat===chat?.id && !busy &&
              !(hint.kind==="missing" && outgoing.length) && <div className="compose-help" role="status">
              {hint.kind==="download" ? work.shared ? "공동 문서는 공동작업에서 저장본 다운로드를 누르세요. 편집 중인 변경은 버전 저장 후 받을 수 있습니다." : work.editor?.name ? <>
                편집기 상단에서 다운로드 아이콘(한글 파일 받기)을 누르세요.
                <button disabled={blocked || work.editor.working} onClick={()=>void work.download()}>한글 파일 받기</button>
              </> : "온편집에서 문서를 열고 하단의 ‘한글 파일 받기’를 누르세요."
              : hint.kind==="original" ? "대화에 첨부된 파일의 ‘원본 다운로드’를 누르세요."
              : <>{hint.kind==="missing" ? "첨부된 파일이 없습니다." : "입력창 왼쪽의 ＋에서 ‘파일 첨부’를 선택하세요."}
                <button disabled={blocked||web} onClick={()=>filePicker.current?.click()}>파일 첨부</button>
                <button disabled={blocked||web} onClick={()=>openSettings("library",false,true)}>문서함에서 선택</button>
              </>}
              <button className="icon-btn" aria-label="안내 닫기" onClick={()=>setHint(undefined)}><Icon name="cross"/></button>
            </div>}
            <div className={directChat ? "toolbar direct" : "toolbar"}>
              {!demo.enabled && <>
                <input type="file" aria-label="첨부할 파일 선택" ref={filePicker} hidden multiple disabled={blocked || web}
                  onChange={e => {
                    const files = Array.from(e.currentTarget.files ?? []);
                    e.currentTarget.value = "";
                    if (files.length) navigate(() => uploadBatch(files));
                  }}/>
                <button ref={attachButton} className="icon-btn attach" title={web ? "공개 웹 검색 사용 중에는 첨부할 수 없습니다" : "첨부 및 자료"}
                  aria-label="첨부" aria-expanded={!!adding} disabled={blocked || web}
                  onClick={e=>addMenu(adding?null:e.currentTarget)}><Icon name="plus" size={19}/><span className="attach-label">자료 첨부</span></button>
                {adding&&<Popover anchor={adding} close={()=>addMenu(null)} label="첨부 및 자료" variant="attach-menu">
                  <button aria-label="파일 첨부" onClick={()=>filePicker.current?.click()}>
                    <Icon name="clip"/><span>파일 첨부<small>내 기기의 문서나 이미지를 질문에 추가</small></span></button>
                  <button aria-label="문서함에서 선택" onClick={()=>openSettings("library",false,true)}>
                    <Icon name="folder"/><span>문서함에서 선택<small>저장한 파일에서 필요한 버전을 첨부</small></span></button>
                  {!offline&&skillAvailable&&(work.canPick||work.canSwitchToSkill)&&
                    <button aria-label="작성 스킬" aria-haspopup="dialog" disabled={blocked} onClick={()=>{addMenu(null);work.pickSkill();}}>
                      <Icon name="book"/><span>작성 스킬 · {work.writing?"직접 선택":work.off?"끔":"자동"}
                      <small>{work.canSwitchToSkill?"편집 문서 연결을 확인하고 작성 스킬 선택":"이번 질문에 적용할 작성 스킬 선택"}</small></span></button>}
                  {canConsult && !!plugins.installed?.length && <><hr/>{plugins.installed}</>}
                </Popover>}
              </>}
              {offline ? <span className="model" title={OFFLINE_NOTICE}>{currentModel}</span> : hosted ? <><label className="model work-model" title={chatModelHint(model)+" · 다음 답변부터 적용됩니다."}>
                <span aria-hidden="true">{modelOption(model)}</span>
                <select aria-label="대화 모델" value={model} disabled={blocked || !!uploading}
                  onChange={e => changeModel(e.currentTarget.value)}>
                  {catalog.map(m => <option key={m.id} title={chatModelHint(m.id)} value={m.id} disabled={m.id===pricePause?.id}>{modelOption(m.id)}</option>)}
                </select><Icon name="down" size={14}/>
              </label>
              </> : <span className="model" title={currentModel}>
                <Brand size={18}/>{directChat ? <span>{currentModel}</span> : currentModel}
              </span>}
              {!demo.enabled && !offline && !directChat && <label className="consent"><input type="checkbox" disabled={blocked}
                checked={approve} onChange={e => A(e.target.checked)}/>모델 전송 승인</label>}
              {bottomScope && scopeActions}
              {demo.enabled && input.length > 6400 && <small className="counter">{input.length.toLocaleString()} / 8,000</small>}
              {busy || backgroundTurn ? <button className="send stop" aria-label="중지" title={stoppingCurrent?"중지 요청 중":"중지"}
                aria-busy={stoppingCurrent} disabled={!(rid || backgroundTurn?.id) || navigating || stoppingCurrent}
                onClick={()=>{
                  const turn=rid||backgroundTurn?.id,active=sessions.current;
                  if(!turn || stoppingCurrent)return;
                  setStopRequested(turn);
                  const stopping=req("/runs/"+turn+"/stop","POST",undefined,storage,AbortSignal.timeout(8000));
                  if(directChat&&active?.turn===turn){
                    G("중지 요청 중");active.transport?.abort();
                  }
                  void stopping.catch(()=>stopFailed(turn));
                }}><Icon name="stop" size={18}/></button>
              : <button className="send primary" disabled={!canSend} aria-label="전송"
                title={offline ? OFFLINE_NOTICE : awaitingPermission ? directChat ? "차단된 자료를 확인하세요" : "첨부 전송을 허용해 주세요" :
                  !approvedForSend ? "모델 전송 승인이 필요합니다" : "전송"}
                onClick={() => send()}><Icon name="send" size={21}/></button>}
            </div>
          </div>
          {!comparing&&directory&&directChat&&!busy&&answerForms.map(f=><button type="button" key={f.id} className="secondary"
            disabled={blocked} onClick={()=>void act(async()=>{
              const blob=await downloadFile(apiRoot+"/files/"+encodeURIComponent(f.id)+"/download",auth,downloadBlob);
              openForm(new File([blob],f.name));
            })}>{f.name} 서식 채우기</button>)}
          {!comparing && (empty || (!busy && attachedForms.length>0)) && directChat && !demo.enabled && !web && !work.visible && !work.attached &&
            <QuickStart collections={openCollections} key={demo.workspace} disabled={blocked||work.blocked}
              draft={!!input||!!selected.length} hasForm={!!attachedForms.length}
              report={offline?undefined:prompt=>{I(prompt);requestComposerFocus(true);}}/>}
          {empty && demo.enabled && !demo.archive && <div className="example-cards">
            {demo.examples.map(item => <button key={item.id} onClick={() => showExample(item)}>
              <b>{item.title}</b><span>{item.subtitle}</span>
            </button>)}
          </div>}
        </div>
      </div>}
      {!example && !studio && <footer className="bottom-note">
        <div>{hosted&&empty&&<Icon name="info" size={14}/>}{materialNotice}
          {hosted&&<> <a href="/about/#structure" target="_blank" rel="noreferrer">이용 안내</a></>}</div>
      </footer>}
    </main>
    {work.visible && (work.frame||work.shared) && <DocumentDivider/>}
    <Documents pinButton={documents&&(currentPin||(!activeTeam&&pinSource&&/\.hwpx$/i.test(work.editor?.name??"")))&&
      <button className="icon-btn document-pin" aria-pressed={!!currentPin?.pinned} disabled={sidebarBusy||work.blocked}
        aria-label={currentPin?.pinned?"사이드바 고정 해제":"사이드바 고정"} title={currentPin?.pinned?"사이드바 고정 해제":"사이드바 고정"}
        onClick={()=>void visitDocument(currentPin??{key:"source-"+pinSource,name:"",pinned:false,touched:0},!currentPin?.pinned)}>
        <Icon name="pin" size={16}/></button>} d={work} busy={busy||navigating} share={teams?link=>{openSettings("library",true);setSharedVersion(link);}:undefined}/>
    </div>
      {work.otherTab&&<Modal title="다른 탭에서 편집 중" close={work.dismissOther} variant="organize">
        <div className="panel-body">
          <p>이 브라우저의 다른 탭에서 편집을 이어가세요. 여기서는 저장본을 읽을 수 있습니다. 저장 전 변경은 포함되지 않습니다.</p>
          <div className="organize-actions">
            <button onClick={work.dismissOther}>취소</button>
            <button className="primary" onClick={work.readOther}>저장본 v{work.otherTab.number} 읽기</button>
          </div>
        </div>
      </Modal>}
    {tools.dialogs}
    {shortcuts&&<Modal title="키보드 단축키" close={()=>showShortcuts(false)}>
      <div className="panel-body">
        <p>대화 검색 <kbd>Ctrl + K</kbd></p>
        <p>단축키 안내 <kbd>Ctrl + /</kbd> (입력칸 밖에서)</p>
        <p>메시지 줄바꿈 <kbd>Shift + Enter</kbd></p>
        <p>창 닫기 <kbd>Esc</kbd></p>
        <small>Mac에서는 Ctrl 대신 ⌘를 사용하세요. 온편집 안에서는 편집기 단축키가 적용됩니다.</small>
      </div></Modal>}
    {searchOpen&&<Modal title="대화 검색" variant="chat-search" close={()=>{Q("");setSearchOpen(false);}}>
      <div className="panel-body">
        <label className="search-field"><Icon name="search"/>
          <input data-initial-focus id="chat-search" type="search" value={query} onChange={e=>Q(e.target.value.trimStart())}
            aria-label="대화 검색" placeholder="대화 제목·본문 검색 · 파일은 문서함에서 검색" autoComplete="off"
            onKeyDown={e=>{
              if(e.nativeEvent.isComposing || e.nativeEvent.keyCode===229)return;
              if(e.key!=="Escape" && e.key!=="Enter")return;
              // Closing the dialog restores focus to its opener. Do not activate it again.
              e.preventDefault();
              e.stopPropagation();
              if(e.key==="Escape"){Q("");setSearchOpen(false);return;}
              if(!e.repeat && results?.length && !navigationBlocked)void openChat(results[0]);
            }}/>
        </label>
        {query&&searchScopes.length>1&&<label className="chat-scope-filter">업무공간
          <select value={searchFilter===null?"":"="+searchFilter}
            onChange={e=>filterSearch(e.target.value?e.target.value.slice(1):null)}>
            <option value="">전체</option>
            {searchScopes.map(scope=><option key={scope} value={"="+scope}>{scopeLabel(scope)}</option>)}
          </select>
        </label>}
        {query && searchFailed ? <p role="alert">대화를 검색하지 못했습니다. 연결 상태를 확인하세요. <button onClick={()=>retrySearch(n=>n+1)}>다시 검색</button></p>
          : <p role="status">{query?results?results.length?"검색 결과 "+results.length+"건":"일치하는 대화가 없습니다.":"검색 중…":recentSearch.length?"최근 대화":"최근 대화가 없습니다."}</p>}
        {(query?results??[]:recentSearch).map(c=>
          <SearchRow key={c.id} row={c} space={query?scopeLabel(c.project??""):undefined} disabled={navigationBlocked} open={()=>void openChat(c)}/>)}
      </div>
    </Modal>}
    {trashOpen&&<Modal title="휴지통" variant="organize trash-panel" close={()=>setTrashOpen(false)}>
      <div className="panel-body"><p className="trash-intro">삭제한 대화는 7일 동안 복구할 수 있습니다. 업무공간 파일과 버전은 별도의 파일 휴지통에서 관리합니다.</p>
        {trashError&&<p role="alert">{trashError}</p>}
        {trashBusy&&<p role="status">불러오는 중…</p>}
        {!trashBusy&&!trashRows.length&&!trashError&&<div className="files-empty"><Icon name="trash" size={32}/><strong>휴지통이 비어 있습니다.</strong></div>}
        {trashRows.slice().sort((a,b)=>b.deleted-a.deleted).map(row=><div className="trash-row" key={row.id}>
          <div><b>{row.title}</b><small>{new Date(row.expires*1000).toLocaleString("ko-KR",{timeZone:"Asia/Seoul",month:"long",day:"numeric",hour:"2-digit",minute:"2-digit"})}까지 복구 가능</small></div>
          <button className="secondary" disabled={trashBusy} onClick={()=>void restoreChat(row)}>복구</button>
        </div>)}
      </div>
    </Modal>}
    {desk&&teams&&worksMenu&&desk.workspace===demo.workspace&&<WorksDesk client={teams} menu={worksMenu}
      draft={desk.draft} docs={desk.ids.flatMap(id=>filesById.get(id)??[])} collections={openCollections}
      insert={text=>{I(old=>old?old+"\n"+text:text);setDesk(undefined);}} close={()=>setDesk(undefined)}/>}
    {form&&directory&&form.account===demo.workspace&&<FormAgent pageLeave={toolPage==="forms"?pageLeave:undefined} initial={form} client={directory} model={model}
      close={()=>setForm(undefined)} editor={async file=>{
        if(!work.enabled||work.starting||work.editor?.working||!work.importLocal)throw Error();
        const id=formUploads.current.get(file)??await work.importLocal(file,"");
        formUploads.current.set(file,id);
        let shown=false;
        await work.openWorkspace({id,name:file.name,openDirect:true},undefined,"",()=>{
          shown=true;setForm(undefined);showCollections(false);
        });
        if(!shown)throw Error();
      }} collect={file=>{
        if(collectionDraft.file.current&&!confirm("기존 취합 요청 초안을 새 서식으로 바꿀까요?"))return;
        collectionDraft.file.save({choice:"manual",manual:file,text:"",openAi:false,requestId:""});
        setForm(undefined);showCollections(true);
      }}/>}
    {collections && directory && <Collections pageLeave={toolPage==="collections"?pageLeave:undefined} formAgent={(file,refs,accept,author)=>openForm(file,refs,accept?f=>{accept(f);setForm(undefined);}:undefined,author)} key={demo.workspace} drafts={collectionDraft} client={directory} close={()=>showCollections(false)}
      planActions={{
        library:(space,level)=>{showCollections(false);openHub(space,!space);fromPlan(level??"mine");},
        download:fileDownload,
        edit:work.enabled?async plan=>{
          showCollections(false);
          await work.openWorkspace({id:plan.source,name:plan.name,openDirect:true},undefined,plan.workspace);
        }:undefined
      }}
      editReport={work.enabled&&work.importLocal?async file=>{
        const id=await work.importLocal!(file,"");
        showCollections(false);
        await work.openWorkspace({id,name:file.name,openDirect:true},undefined,"");
      }:undefined}
      resumePlan={typeof collections==="object"&&"resume" in collections?collections.resume:undefined}
      weekly={collections==="weekly"||typeof collections==="object"&&"resume" in collections}
      composer={typeof collections==="object"&&!("resume" in collections)?collections:{text:input,files:attachedForms}}
      spaces={me?.workspaces} read={req} download={saveBlob}
      refresh={()=>{notifyLibraryChanged();refreshPages(n=>n+1);}}/>}
    {coauthor && teams?.openPanel && <Coauthor all={()=>{showCoauthor(false);openSettings("library",true);}} blank={coauthor==="new"} liveOrigin={demo?.liveOrigin} client={teams} close={()=>showCoauthor(false)}
      refresh={()=>{notifyLibraryChanged();refreshPages(n=>n+1);void currentFileUpdate().then(setDocs).catch(()=>setLibraryState("failed"));}}/>}
    {personalCopy&&settings==="library"&&<Modal title="공유 문서를 개인 편집으로 열기" variant="organize" close={()=>askPersonalCopy(undefined)}>
      <div className="panel-body">
        <p>{personalCopy.name} · 저장본 v{personalCopy.version}</p>
        <p>저장하지 않은 공동 작업 내용은 포함되지 않습니다. 공동편집 중에는 사본으로만 저장할 수 있습니다.</p>
        <button className="secondary" data-initial-focus onClick={()=>askPersonalCopy(undefined)}>취소</button>{" "}
        <button className="primary" disabled={blocked||web} onClick={()=>void openLibraryFile(personalCopy)}>개인 편집으로 열기</button>
      </div>
    </Modal>}
    {settings && me && !demo.enabled && <Modal docked={docked} key={settings} title={settings==="library"?picking?"파일 첨부":hubSpace||hubMode==="spaces"?"내 업무공간":"문서함":"개인화"}
      navigation={settings==="library"&&!picking?<div className="desk-top"><div ref={setLibraryHeader} className="desk-slot"/>{alerts.button}</div>:undefined}
      close={()=>{
        if(settings==="library"&&picking)requestAnimationFrame(()=>attachButton.current?.focus());
        resetMemory();if(importsOnly)viewMemories(false);setSharedVersion(undefined);setTeamView(false);showSettings(null);
      }} variant={"settings "+settings+(settings==="library"&&!picking?" hub-full":"")}>
      <div className="panel-body" ref={libraryBody} key={settings} onKeyDown={e=>{
        if(!editingMemory||e.key!=="Escape"||e.defaultPrevented||e.nativeEvent.isComposing)return;
        if(e.target instanceof Element&&e.target.closest("dialog")!==e.currentTarget.closest("dialog"))return;
        e.preventDefault();
        e.stopPropagation();
        cancelMemoryEdit();
      }}>
        {notice}
        {settings==="library"&&picking&&<small className="attach-notice">{materialNotice} 공유받은 문서는 개인 대화에 직접 첨부할 수 없습니다.</small>}
        {settings==="library"&&openingFile&&<div role="status">온편집에서 여는 중… {openingFile.name} · v{openingFile.version}</div>}
        {me.previousPrivate && <div className="data-row">
          <b>이전 모델별 자료</b>
          {offline||internal?<p>이전 모델 전용으로 보관한 대화·자료·기억은 내부 AI에 자동으로 제공하지 않습니다.</p>:<>
          <p>통합 전 대화·자료·기억은 기존 모델에서만 사용합니다. 공동 사용을 허용해도 차단한 파일과 철회한 기억은 제외됩니다.</p>
          <button className="secondary" disabled={blocked} onClick={()=>{
            if(confirm("기존에 허용한 대화·자료·기억을 다음 질문부터 "+
              (me.commonModels?.map(id=>info(id)?.name??id).join(", ")||"현재 모델")+"에서 함께 사용하도록 할까요?"))
              void navigate(async()=>{await req("/account/share-previous","POST"); await refresh();});
          }}>{me.commonModels?.length===2?"두 모델에서 함께 사용":"허용 모델에서 함께 사용"}</button></>}
        </div>}
        {libraryState==="loading" ? <p role="status">목록을 불러오는 중…</p>
        : libraryState==="failed" ? <p role="alert">목록을 불러오지 못했습니다. <button className="secondary" onClick={()=>void fetchLibrary()}>다시 시도</button></p>
        : settings === "library" ? <FileLibrary experience={me.experience!==undefined&&!picking&&<button className="secondary" onClick={startPractice}>
            <Icon name="folder"/>{me.experience?"온AI 체험하기":"체험 업무공간 설치 · 보관 문서 보기"}</button>} currentChat={chat?.head&&!studio?chat.id:undefined}
          sharingChanged={()=>{notifyLibraryChanged();void refresh().catch(()=>E("공유 상태를 다시 불러와 주세요."));}}
          resumePlan={planLibrary&&!picking?workspace=>{
            showSettings(null);fromPlan(undefined);
            showCollections({resume:{level:planLibrary,workspace}});
          }:undefined}
          createDocument={common&&work.enabled?space=>{showSettings(null);void work.openWorkspace("blank",undefined,space);}:undefined}
          ask={(space,note)=>{if(!input.trim()&&!selected.length||confirm("입력 중인 내용을 두고 업무공간에서 새 대화를 시작할까요?"))void startChat(undefined,{space,note});}}
          origin={returnToSource} goChat={id=>{showSettings(null);void openChat({id,title:"",head:null,turns:[]});}}
          olderDocuments={last=>directory?teamRequest(directory,"/recent-documents?before="+last.touched+"&key="+encodeURIComponent(last.key)):Promise.resolve([])}
          spaceDrop={docked?spaceDrop:undefined} header={libraryHeader} mode={hubMode} navigate={openHub} pinRecent={(d,pin)=>void visitDocument(d,pin)}
          historyFiles={documents} visitFile={d=>void visitDocument(d)} picking={picking} teams={teams} team={inTeam&&teamView} switchLibrary={switchLibrary} invitations={invitations} link={sharedVersion} onSpace={setHubSpace} docked={docked} filters={filters} key={demo?.workspace+":"+storage+":"+hubKey} docs={docs} selected={selected}
          blocked={blocked||!!openingFile} web={web} directChat={directChat} editorOpen={!!work.editor}
          conversationScope={sourceSpace} discover={automaticSearch} model={model}
          spaces={me.workspaces} read={req} manage={manageWorkspace} paged={common} revision={libraryRevision} remember={remember}
          modelName={id=>info(id)?.name} permit={permit}
          upload={uploadWorkspaceFiles} open={work.enabled ? doc=>doc.sharedTeam?askPersonalCopy(doc):void openLibraryFile(doc) : undefined}
          resumeDraft={common&&work.enabled?(item)=>void work.openWorkspace({id:item.source??item.slot,name:item.name,resume:item},item.chat):undefined}
          download={doc=>act(()=>fileDownload(doc))}
          attach={(...ids)=>{
            showSettings(null);
            requestComposerFocus(true);
            setRemoved(undefined);
            select(old=>[...new Set([...old,...ids])]);
          }}
          remove={async id=>{
            if(common)await work.changeFileAccess(()=>req("/workspace-bin","POST",{source:id}));
            else await req("/files/"+id,"DELETE");
            select(old=>old.filter(item=>item!==id));
            notifyLibraryChanged();
            await refresh();
          }}>
          {scopeControl}
        </FileLibrary> : <section id="memories">
          {!hosted && <div className="chat-preferences">
            <label><input type="checkbox" checked={history && !web} disabled={blocked || web}
              onChange={e => {H(e.target.checked); }}/>과거 대화 검색</label>
            <label><input type="checkbox" checked={web} disabled={blockedWeb || blocked}
              onChange={e => W(e.target.checked)}/>공개 웹 검색 허용</label>
            {blockedWeb && <small>{supportsWeb ?
              "첨부와 과거 대화 검색이 없는 새 대화에서 사용할 수 있습니다." : "현재 모델은 웹 검색을 지원하지 않습니다."}</small>}
            <label><input type="checkbox" checked={correction} disabled={blocked||work.attached}
              onChange={e => {C(e.target.checked); }}/>정정·맥락 재구성</label>
          </div>}
          <label className="personal-switch">
            <span><b>{hosted?"이전 대화·기억·파일 자동 활용":"기억 활용"}</b>
              {hosted?<><small>현재 업무 범위에서 관련 대화와 파일을 찾고 저장된 기억을 답변에 반영합니다.</small>
              </>:<small>답변할 때 저장한 기억을 참고합니다. 과거 대화 검색은 위에서 따로 설정할 수 있습니다.</small>}
            </span>
            <input type="checkbox" role="switch" aria-label={hosted?"이전 대화·기억·파일 자동 활용":"기억 활용"} checked={!!me.personalize} disabled={blocked}
              onChange={e => navigate(async () => {
                const enabled = e.target.checked;
                await req("/personalize","PUT",{enabled});
                if (directChat && !hosted) H(enabled);
                await refresh();
              })}/>
          </label>
          {common && <label className="personal-switch">
            <span><b>자동 기억 생성</b>
              <small>{me.personalize?"대화에서 담당 업무와 자주 쓰는 작성 방식을 기억합니다.":"위 설정을 켜면 자동 기억 생성을 선택할 수 있습니다."}</small>

              {daily && me.personalize && me.autoMemory && <small className="memory-status" role="status">{dailyStatus(daily)}</small>}
            </span>
            <input type="checkbox" role="switch" aria-label="자동 기억 생성" checked={!!me.personalize && !!me.autoMemory}
              disabled={blocked || !me.personalize} onChange={e=>{
                const enabled=e.currentTarget.checked;
                void navigate(async()=>{
                  await req("/account/auto-memory","PUT",{enabled},me.commonModels?.includes(model)?model:storage);
                  await refresh();
                });
              }}/>
          </label>}
          {hosted&&<details className="memory-help"><summary>자동 활용과 기억 저장 자세히</summary>
            <p>자동 활용을 끄면 이전 대화와 파일 자동 검색, 기억 활용{common?"과 새 기억 자동 저장":""}이 멈춥니다. 저장된 내용은 남으며 대화 목록에서 직접 검색할 수 있습니다.</p>
            {common&&<p>매일 오전 3시(한국 시간)에 새 대화를 정리합니다. ‘이번만’ 요청은 제외합니다. 자동 기억 생성만 끄면 기존 기억과 자료 검색은 계속 사용할 수 있습니다.</p>}
          </details>}
          {common && me.personalize && me.autoMemory && daily?.confirmation &&
            <button type="button" className="secondary memory-reconnect" disabled={blocked} onClick={()=>{
              if (!confirm((info(daily.model)?.name ?? daily.model)+"의 현재 연결로 자동 기억 정리를 재개할까요? 대기 중인 대화 중 지금도 사용이 허용된 내용이 다음 정리 때 이 모델로 전송됩니다.")) return;
              void navigate(async()=>{
                await req("/account/auto-memory/reconnect","PUT",{confirmation:daily.confirmation},daily.model);
                await refresh();
              });
            }}>기억 정리 재개 전 연결 확인</button>}
          {threadOnly&&<p>지금 선택한 모델에는 이 계정의 기억이 전달되지 않습니다.</p>}
          {!hosted&&!me.personalize&&<p>꺼 두어도 저장된 기억은 남습니다.</p>}
          {hosted && demo?.accountLogin && <>
            <label className="personal-switch">
              <span><b>모두를 위한 AI 모델 개선</b>
                <small>끄면 이후 대화를 모델 개선 대상에서 제외합니다. 자동 기억과 서비스 운영 기록에는 영향을 주지 않습니다. 첨부파일과 공동문서 원문은 참여 여부와 관계없이 제외됩니다.</small>
              </span>
              <input type="checkbox" role="switch" aria-label="모두를 위한 AI 모델 개선"
                checked={demo.modelImprovement !== false} disabled={blocked}
                onChange={ev=>{
                  const enabled=ev.currentTarget.checked;
                  void navigate(async()=>{
                    const res=await fetch("/work/model-improvement",{method:"PUT",headers:auth,body:String(enabled),redirect:"error"});
                    if(res.status!==204) throw Error("모델 개선 설정을 저장하지 못했습니다.");
                    setDemo(prev=>prev?.workspace===demo.workspace && prev ? {...prev,modelImprovement:enabled}:prev);
                  });
                }}/>
            </label>
            <small className="policy-note"><a href="/about/#terms" target="_blank" rel="noreferrer">서비스 이용약관</a> · <a href="/about/#privacy" target="_blank" rel="noreferrer">개인정보 처리방침</a></small>
          </>}
          <div className="memory-heading"><h3>저장한 기억</h3>
            {!editingMemory&&<div className="memory-actions">
              {common&&!threadOnly&&<button className="secondary" disabled={blocked} onClick={()=>{
                reportImport("");memoryIssue("");showMemoryImport(true);
              }}><Icon name="download" size={15}/>기억 가져오기</button>}
              <button className="secondary" disabled={blocked} id="memory-new" onClick={()=>{MB("");setEditingMemory("new");}}>
                <Icon name="plus" size={15}/>선호 추가</button>
            </div>}
          </div>
          {importNotice&&!editingMemory&&<p role="status" className="transfer-note">{importNotice}</p>}
          {editingMemory?<form className="preference-form" onSubmit={e=>{
            e.preventDefault();
            const prior=editingMemory==="new"?null:editingMemory;
            if(blocked||!memoryBody.trim())return;
            void navigate(async()=>{
              await req("/memories/"+(prior?.id??"new"),"PUT",{
                body:memoryBody.trim(),kind:prior?.kind??"preference",scope:prior?.scope??"global",
                active:prior?.confirmed?!!prior.active:true,confirmed:true,
              });
              if(!prior)viewMemories(false);
              resetMemory();
              await refresh();
            });
          }}>
            <label>{editingMemory==="new"?"선호하는 답변 방식":"기억 내용"}
              <textarea id="memory-body" autoFocus placeholder="예) 결론을 먼저 쓰고 수치는 표로 보여 줘." rows={3}
                value={memoryBody} onChange={e=>MB(e.target.value)}/>
            </label>
            {editingMemory!=="new"&&editingMemory.imported ? <>
              <MemoryUse label="기억" usage={editingMemory.imported.usage}
                workspace={editingMemory.scope==="global"?"":editingMemory.scope} spaces={me.workspaces??[]} disabled={blocked}
                change={({usage,workspace})=>{
                  const imported=editingMemory.imported!;
                  setEditingMemory({...editingMemory,imported:{...imported,usage},scope:workspace||"global",
                    kind:usage==="default"?"preference":imported.section===4?"progress":"fact"});
                }}/>
              <small>지정한 범위의 대화에서만 참고합니다. 내 기억은 업무공간 구성원과 공유되지 않습니다.</small>
            </> : <small>{editingMemory==="new"?"이 계정의 모든 업무에 적용할 선호만 적어 주세요.":
              "적용 범위 · "+memoryScope(editingMemory,me.workspaces)}</small>}
            <div className="organize-actions"><button className="secondary" type="button" disabled={blocked} onClick={cancelMemoryEdit}>취소</button>
              <button className="primary" disabled={blocked||!memoryBody.trim()}>저장</button></div>
          </form>:viewingImports?
            <p>{me.personalize?"수정에서 활용 방식과 업무공간을 바꿀 수 있습니다. 내 기억은 나에게만 보입니다.":
              "기억 활용이 꺼져 있어 저장한 항목은 답변에 쓰이지 않습니다."}</p>:
            <p>대화 중에도 “기억해 줘”라고 알려 줄 수 있습니다. 대화를 옮기거나 삭제해도 기억은 남고, 기억을 삭제해도 원래 대화는 남습니다.</p>}
          {!!importedMemories.length&&<div className="memory-tabs" role="group" aria-label="기억 목록">
            <button aria-pressed={!viewingImports} onClick={()=>viewMemories(false)}>전체 기억</button>
            <button aria-pressed={viewingImports} onClick={()=>viewMemories(true)}>가져온 기억 {importedMemories.length}</button>
          </div>}
          <div className="memory-filters">
            <input type="search" id="memory-query" aria-label="기억 검색" placeholder={viewingImports?"내용, 출처, 업무공간 검색":"기억 검색"} value={memoryQuery} onChange={e=>filterMemory(e.target.value)}/>
            <select aria-label="기억 분류" value={memoryType} onChange={e=>classifyMemory(e.target.value)}>
              <option value="">모든 기억</option>{viewingImports?
                MEMORY_SECTIONS.map((name,i)=><option key={name} value={i+1}>{name}</option>):
                Object.entries(memoryKind).map(([key,name])=><option key={key} value={key}>{name}</option>)}
            </select>
          </div>
          {!filteredMemories.length&&!memoryError&&!blocked&&(memoryQuery.trim()||memoryType)&&<div>
            <p role="status">검색 조건에 맞는 기억이 없습니다.</p>
            <div className="organize-actions">
              {memoryQuery&&<button type="button" className="secondary" onClick={()=>{filterMemory("");document.getElementById("memory-query")?.focus();}}>검색어 지우기</button>}
              <button type="button" className="secondary" onClick={()=>{viewMemories(false);document.getElementById("memory-query")?.focus();}}>전체 기억 보기</button>
            </div>
          </div>}
          {memoryGroups.map(({name,entries})=>!!entries.length&&<React.Fragment key={name}>
            {name&&<h4 className="memory-group">{name} <span>{entries.length}</span></h4>}
            {entries.map(m=><div key={m.id} className={m.imported?"data-row imported-record":"data-row"}>
            {m.imported&&<span className="memory-placement">{viewingImports&&m.active?
              (m.scope==="global"?"모든 업무":workspaceTitle(me.workspaces,m.scope)+"에서만"):memoryScope(m,me.workspaces)}</span>}
            <small className="memory-origin">{m.imported?m.source:memoryKind[m.kind]+" · "+memoryScope(m,me.workspaces)}
              {m.dailyModel?" · 매일 기억 정리 · "+(info(m.dailyModel)?.name||m.dailyModel):!!m.basis?.length && " · 반복 요청으로 자동 저장"}
              {m.updated ? " · "+new Date(m.updated*1000).toLocaleDateString("ko-KR",{timeZone:"Asia/Seoul"}):""}
              {!m.confirmed?" · 확인 대기":!m.active?" · 사용 중지":""}</small>
            <p>{m.body}</p>
            <div className="data-actions">
              {m.source?.startsWith("T") && me.workspaces && <button disabled={blocked}
                onClick={()=>returnToSource(m.source)}>근거 대화</button>}
              {m.basis?.map((tid,i)=><button key={tid} disabled={blocked}
                onClick={()=>returnToSource(tid)}>{["progress","background","role"].includes(m.kind)?"이전 근거":"반복 근거"} {i+1}</button>)}
              <button disabled={blocked||!!editingMemory} id={"memory-"+m.id} onClick={()=>{MB(m.body);setEditingMemory(m);
                requestAnimationFrame(()=>document.getElementById("memory-body")?.focus());}}>{m.confirmed?"수정":"검토"}</button>
              {!!m.confirmed && <button disabled={blocked||!!editingMemory} onClick={()=>navigate(async()=>{
                await req("/memories/"+m.id,"PUT",{body:m.body,kind:m.kind,scope:m.scope,active:!m.active,confirmed:true});
                await refresh();
              })}>{m.active?"사용 중지":"다시 사용"}</button>}
              <ConfirmAction key={m.id} danger disabled={blocked||!!editingMemory} title="이 기억을 삭제할까요?"
                description="원래 대화는 유지됩니다." action="삭제" run={()=>void navigate(async()=>{
                  await req("/memories/"+m.id,"DELETE");
                  if(viewingImports&&importedMemories.length===1)viewMemories(false);
                  await refresh();
                })}>삭제</ConfirmAction>
            </div>
          </div>)}</React.Fragment>)}
          {!viewingImports&&me.workspaces&&<Decisions chat={studio?null:chat} account={!!common} items={mem.filter((m):m is Decision=>m.kind==="decision")}
            docs={docs} spaces={me.workspaces} home={common ? undefined : storage} origin={returnToSource} save={saveLink} enabled={!!me.personalize} disabled={blocked}/>}
        </section>}
      </div>
    </Modal>}
    {settings==="memories"&&me&&common&&!threadOnly&&importingMemory&&<MemoryTransfer
      key={demo.workspace} enabled={!!me.personalize} close={()=>showMemoryImport(false)}
      spaces={me.workspaces??[]}
      memories={mem.filter((m):m is Memory=>m.kind!=="decision")}
      save={async batch=>{
        const {added,skipped}=await req("/memories/import","POST",batch);
        const latest=await req("/memories").catch(()=>null);
        if(latest) setMem(latest);
        viewMemories(true);showMemoryImport(false);
        requestAnimationFrame(()=>document.querySelector(".memory-heading")?.scrollIntoView({block:"start"}));
        reportImport(`기억 ${added}개를 저장했습니다.`+(skipped?` 중복 ${skipped}개는 건너뛰었습니다.`:"")+
          (latest?"":" 목록을 다시 확인하려면 개인화를 닫았다가 열어 주세요."));
      }}/>}
    {evidence && <Modal title={markdownView?"답변 원문(Markdown)":"출처 원문"} closeLabel={markdownView?"답변 원문 닫기":"원문 닫기"} close={() => EV("")} variant="evidence">
      <div className="panel-body">
        {retrySource&&<button disabled={readingSource} className="secondary" onClick={()=>void see(retrySource.turn,retrySource.number,retrySource.start)}>S{retrySource.number} 원문 다시 시도</button>}
        {referencePage&&<section aria-label="원문 표시 범위">
          <strong role="status">S{referencePage.number} · 추출된 {referencePage.total}구간 중 {referencePage.start}~{referencePage.start+referencePage.count-1} 표시 · {referencePage.range}</strong>
          <p>현재 화면에 표시하지 않은 구간 {referencePage.total-referencePage.count}개 · 모델이 읽은 범위와 다를 수 있습니다.</p>
          {[-100,100].map(step=><button key={step} className="secondary" disabled={readingSource||referencePage.start+step<1||referencePage.start+step>referencePage.total}
            onClick={()=>void see(referencePage.turn,referencePage.number,referencePage.start+step)}>{step<0?"이전":"다음"} 구간</button>)}
        </section>}
        {origin?.startsWith("T") && !example && me?.workspaces && <button className="secondary" disabled={blocked}
          onClick={()=>returnToSource(origin)}>원래 대화로 이동</button>}
        {origin?.startsWith("D") && filesById.has(origin) && <button className="secondary"
          onClick={()=>void act(()=>fileDownload(filesById.get(origin)!))}>이 버전 원본 다운로드</button>}
        {origin?.startsWith("D") && common && /^(page \d+|image)\/OCR \d+$/.test(scanLocation) &&
          <button className="secondary" onClick={()=>void act(async()=>{
            const id=evidenceId.current;
            const v=await req("/files/"+origin+"/ocr?location="+encodeURIComponent(scanLocation));
            if(id===evidenceId.current)setScanImage(v.image);
          })}>원본 이미지 확인</button>}
        {slides && <>
          {slides.map((pic,i)=><figure key={i} style={{margin:"0 0 1rem"}}>
            <figcaption>슬라이드 {pic.page} · 삽입된 원본 그림</figcaption>
            <img style={{maxWidth:"100%"}} alt={"슬라이드 "+pic.page+" 그림 "+(i+1)} src={"data:"+pic.mime+";base64,"+pic.data}/>
          </figure>)}
          <small>그림은 일부만 표시될 수 있습니다. 표식이 보이지 않으면 원본 파일을 확인하세요.</small>
          <h4>추출한 텍스트</h4>
        </>}
        {connectorEvidence?.url && <a className="connector-evidence-link" href={connectorEvidence.url} target="_blank" rel="noopener noreferrer">
          <Icon name="external" size={16}/>{connectorEvidence.url}
        </a>}
        {connectorEvidence?.statistics ? <>
          <h3>모델에 전달한 집계 내용</h3>
          <pre className="statistics-summary" tabIndex={0}>{evidence}</pre>
          <StatisticsSummary data={connectorEvidence.statistics} collapsed/>
          <StatisticsEvidence key={connectorEvidence.statistics.digest} data={connectorEvidence.statistics} save={saveBlob}/>
        </> : <pre>{evidence}</pre>}
        {reviewEvidence?.reviewUnknown && <p>본문과 검토 메모를 구분할 수 없어 해당 구간을 숨겼습니다. 원본 파일에서 확인하세요.</p>}
        {!!reviewEvidence?.reviewComments?.length && <details key={[origin,scanLocation].join("/")} className="citation-review">
          <summary>검토 메모 보기</summary>
          {reviewEvidence.reviewComments.map((comment,i)=><pre key={i}>{comment}</pre>)}
        </details>}
        {origin?.startsWith("D")&&/\.xml(?:\/|$)/i.test(scanLocation)&&
          <details><summary>상세 위치</summary><code>{scanLocation}</code></details>}
        {scanImage && <img style={{maxWidth:"100%"}} alt="OCR 원본과 추정 셀 위치" src={"data:image/jpeg;base64,"+scanImage}/>}
      </div>
    </Modal>}
  </div>;
}
const root=createRoot(document.getElementById("root")!);
let invitation:string|undefined;
let navigation=0;
function enterRoute(){
  if(hosted&&(location.hash==="#practice"||location.hash.startsWith("#practice="))){
    if(navigation){location.reload();return;}
    const code=location.hash.slice(10);
    void import("./FormExercise").then(({default:Exercise})=>root.render(<Exercise key={code} code={code}/>));return;
  }
  if(hosted&&location.hash.startsWith("#intake=")){
    if(navigation){location.reload();return;}
    root.render(<IntakeClaim code={location.hash.slice(8)}/>);return;
  }
  if(hosted&&location.hash.startsWith("#invite=")&&!teamLocation()){
    if(navigation){location.reload();return;}
    history.replaceState(null,"",location.pathname+location.search);
    root.render(<main className="guest-page"><section className="organize coauthor">
      <h1>유효하지 않은 초대 링크입니다</h1>
      <p>초대한 분에게 전체 링크를 다시 요청해 주세요.</p>
      <a href="/">온AI 홈으로 돌아가기</a>
    </section></main>);
    return;
  }
  const code=hosted && location.hash.startsWith("#join=") ? location.hash.slice(6) : undefined;
  // The account app also accepts one-use member invitations and shared versions.
  // Pasting a fragment into an existing tab must run the same checks as a fresh visit.
  if(navigation && code===invitation && !teamLocation())return;
  if(navigation && invitation===undefined){
    // Preserve the regular app's unsaved-document unload guard.
    location.reload();
    return;
  }
  invitation=code;
  const visit=++navigation;
  root.render(code===undefined?<App/>:<GuestPage key={visit} code={code} fill={(account,auth)=>{
    if(visit!==navigation || location.hash!=="#join="+code)return;
    invitation=undefined;
    history.replaceState(null,"",location.pathname+location.search);
    let once:FormStart|undefined={account,invitation:auth};
    root.render(<App startForm={()=>{const start=once;once=undefined;return start;}}/>);
  }} open={joined=>{
    if(visit!==navigation || location.hash!=="#join="+code)return;
    invitation=undefined;
    history.replaceState(null,"",location.pathname+location.search);
    root.render(<App joined={joined}/>);
  }}/>);
}
enterRoute();
if(hosted)window.addEventListener("hashchange",enterRoute);

function LinkedFiles({files,blocked,open}:{files:RecentDocument[];blocked:boolean;open:(d:RecentDocument)=>void}){
  const [anchor,setAnchor]=useState<HTMLElement|null>(null);
  return <>
    <button className="linked-files" aria-expanded={!!anchor} aria-label={"연결 문서 "+files.length+"개"}
      onClick={e=>setAnchor(anchor?null:e.currentTarget)}>
      <Icon name="file" size={16}/><span>연결 문서</span>{files.length}<Icon name="down" size={14}/>
    </button>
    {anchor&&<Popover anchor={anchor} label="연결 문서" align="end" close={()=>setAnchor(null)}>
      {files.map(d=><button key={d.key} className="linked-entry" disabled={blocked}
        onClick={()=>{setAnchor(null);open(d);}}>
        <Icon name={d.team?"people":"file"} size={17}/><span>{d.name}</span>
      </button>)}
    </Popover>}
  </>;
}
