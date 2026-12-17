import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { Brand, WelcomeBook, Icon, Modal, Popover } from "./ui";
import { Entry } from "./entry";
import { AccountEntry, RecoveryCode } from "./AccountEntry";
import { Assessment, reader, readerPath } from "./Assessment";
import { Sidebar, exampleTitle, groupOf, sections, shortcut, type Change, type Navigation } from "./sidebar";
import { Body, Message } from "./messages";
import { useDocuments, DocumentActions, Documents, SelectionCard } from "./documents";
import { useSkillShortcuts } from "./WritingSkills";
import { explain, type WorkingEdit } from "./onedit";
import { apiFor, hosted, preferredModel, type Model, type ModelInfo } from "./site";
import { ChatScope, Decisions, Discovery, FileScope, type Space, type Decision } from "./workspace";
import "./style.css";
import "./documents.css";
import "./navigation.css";

type FileIndex={id:string; newest:string; editions:number; origin:string|null; model:string|null; ready:number; total:number};
export type Doc = {
  id: string;
  name: string;
  status: string;
  version: number;
  approved: number;
  pending?: boolean;
  workspace?: string|null;
  warnings: string;
};
export type Memory = {
  id: string;
  source: string;
  basis?: string[];
  dailyModel?: Model;
  matchingWork?: boolean;
  updated: number;
  scope: string;
  kind: "preference"|"method"|"fact"|"experience";
  body: string;
  active: number;
  confirmed: number;
};
type Ref = { source: string; title: string; location: string; excerpt?: string };
type MethodReceipt = {
  kind:"builtin" | "draft" | "reference"; key?:string; title?:string; sha256?:string;
  template?:string; example?:string; reference?:string;
  selection?:"manual"|"auto"; style?:string; styleTitle?:string; version?:number;
  delivery?:"revision"; submissions?:{id:string;version:number}[]; initialExcerpts?:number[];
};
export type Turn = {
  id: string;
  receipts?: {documentMode?: "ask"|"edit"|"working"|"compose"; presentation?: string;
    operation?:string; result?:string;
    contextReferences?:number[];
    memoryActions?: ("save"|"update"|"forget")[];
    memoryReason?: "repeated_preference";
    requestedWriting?: MethodReceipt; writingSkill?: MethodReceipt; writingSkills?: MethodReceipt[];
    writingMode?:"auto"|"off"; writingUnavailable?:boolean}[];
  provider?: string;
  model?: Model | null;
  workspace?: string;
  question: string;
  answer: string;
  status: string;
  refs: Ref[];
  attachments: string[];
  archive_files?: { id: string; name: string; provenance: string }[];
};
export type Chat = { id: string; title: string; head: string | null; turns: Turn[]; storage?: Model; updated?: number; pinned?: boolean; project?: string|null };
export type Example = Chat & {
  subtitle: string;
  documents: { name: string; text: string }[];
  kind?: "reference" | "chatnext" | "direct" | "gemma" | "inkling" | "solar";
};
export type Demo = { enabled: boolean; examples: Example[]; archive?: boolean; workspace?: string | null;
  accountLogin?: boolean; signupDevice?:boolean; email?: string|null; previous?:boolean; delivery?:"email"|"screen"; archiveOpen?:boolean;
  modelCatalog?: ModelInfo[] };
export type Me = { org: string; personalize: number; provider: string; onedit?: boolean;
  commonModels?:Model[]; previousPrivate?:boolean; autoMemory?:boolean;
  dailyMemory?:{model:Model;slot:number;state:string;added:number;merged:number;skipped:number;calls:number}|null;
  workspaces?:Space[]; direct_chat?: boolean; upload_bytes?: number };

function dailyStatus(d: NonNullable<Me["dailyMemory"]>) {
  if (!d.slot) return "새 대화부터 정리합니다.";
  const date=new Date(d.slot*1000).toLocaleDateString("ko-KR",{timeZone:"Asia/Seoul",month:"long",day:"numeric"});
  const counts=[d.added && "추가 "+d.added+"건",d.merged && "통합 "+d.merged+"건"].filter(Boolean).join(" · ") || "새로 저장한 기억 없음";
  return date+" · "+(d.state==="running"?"정리 중":d.state==="done"?counts:
    "미완료 · 다음 정리 때 남은 대화를 다시 확인합니다.");
}

function memoryScope(m:Memory) {
  if (m.scope==="global") return m.matchingWork?"관련 업무만":"전체 업무";
  return m.scope?"업무 · "+m.scope:"저장한 대화만";
}

const fileStatus: Record<string, string> = {
  extracted: "본문 추출 완료",
  visual: "이미지",
  partial: "일부만 추출됨",
  failed: "본문 추출 실패",
};

function modelName(provider?: string) {
  if (provider === "openai/gpt-6-luna") return "GPT-6 Luna";
  const model = provider?.split("/")[1] || "";
  if (model === "solar-mini-4-5-261203") return "Solar Mini 4.5";
  if (provider?.includes("inkling-2-small")) return "Inkling 2 Small";
  if (provider?.includes("gemma-4-31b-it")) return "Gemma 4 31B";
  if (provider?.startsWith("local/")) return "로컬 모델";
  return "갈피";
}

const mobileWidth = window.matchMedia("(max-width: 760px)");
function initialDark() {
  const preference = localStorage.getItem("galpi-theme");
  return preference ? preference === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches;
}

function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob),
    a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function App() {
  const [demo, setDemo] = useState<Demo | null>(null);
  const canRead = reader && !!(demo?.accountLogin ? demo.archiveOpen : demo?.workspace);
  const catalog = demo?.modelCatalog ?? [];
  const info = (id?: Model | null) => catalog.find(m => m.id === id);
  const [storage, setStorage] = useState<Model>("");
  const [model, setModel] = useState<Model>("");
  const apiRoot = apiFor(storage);
  function choose(next: Model) {
    const selected = info(next);
    if (!selected) return;
    setModel(next);
    sessionStorage.setItem("galpi-model", next);
    if (!selected.web) W(false);
  }
  const [gate, setGate] = useState(false);
  const [signingIn, setSigningIn] = useState(false);
  const [dark, setDark] = useState(initialDark);
  const [mobile, setMobile] = useState(mobileWidth.matches);
  const [collapsed, setCollapsed] = useState(false);
  const [help, setHelp] = useState(false);
  const [showDown, setShowDown] = useState(false);
  const [uploading, setUploading] = useState("");
  const [example, setExample] = useState<Example | null>(null);
  const [archiveItems, setArchiveItems] = useState<Example[] | null>(null);
  const [archiveError, setArchiveError] = useState("");
  const [archiveBusy, setArchiveBusy] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [copied, setCopied] = useState<string | null>(null);
  const [token, key] = useState(hosted ? "" : sessionStorage.getItem("chatnext") || ""),
    [me, setMe] = useState<Me | null>(null);
  const common = !!me?.commonModels?.includes(storage);
  const daily = me?.dailyMemory;
  const threadOnly = hosted && model !== storage && !(common && me?.commonModels?.includes(model));
  const [list, setList] = useState<Chat[]>([]),
    [chat, setChat] = useState<Chat | null>(null),
    [query, Q] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);
  const [adding, addMenu] = useState<HTMLElement|null>(null);
  const [navigation, setNavigation] = useState<Navigation>({version:0,projects:[],manual:[]});
  const [listState, setListState] = useState<"loading"|"ready"|"failed">(hosted?"loading":"ready");
  const [libraryState, setLibraryState] = useState<"loading"|"ready"|"failed">(hosted?"loading":"ready");
  const [newProject, setNewProject] = useState<string>();
  const sidebarEpoch=useRef(0);
  const libraryEpoch=useRef(0);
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
  const directChat = demo?.enabled === false && me?.direct_chat === true;
  const approvedForSend = demo?.enabled || directChat || approve;
  const [navigating, NV] = useState(false);
  const [settings, showSettings] = useState<"library" | "memories" | null>(null);
  const [fileQuery, findFile]=useState("");
  const [fileIndex,setFileIndex]=useState<Map<string,FileIndex>>();
  const [indexError,setIndexError]=useState(false);
  const [newestOnly,onlyLatest]=useState(false);
  useEffect(()=>{
    let live=true;
    setIndexError(false);
    if(settings!=="library" || !common) {
      findFile(""); onlyLatest(false); setFileIndex(undefined);
      return;
    }
    setFileIndex(undefined);
    const timer=window.setTimeout(()=>void req("/account/library","POST",{query:fileQuery})
      .then((rows:FileIndex[])=>{if(live)setFileIndex(new Map(rows.map(r=>[r.id,r])));})
      .catch(()=>{if(live)setIndexError(true);}),fileQuery?160:0);
    return ()=>{live=false;clearTimeout(timer);};
  },[settings,common,fileQuery,docs,storage]);
  const foundDocs=common && fileIndex ? docs.filter(d=>{
    const detail=fileIndex.get(d.id);
    return !!detail && (!newestOnly || d.id===detail.newest);
  }):common && fileQuery && !indexError ? []:docs;
  const [dropping, setDropping] = useState(false);
  const [busy, B] = useState(false),
    [live, L] = useState(""),
    [pending, P] = useState(""),
    [progress, G] = useState(""),
    [rid, R] = useState(""),
    [error, E] = useState("");
  const [memoryBody,MB]=useState("");
  const [editingMemory,setEditingMemory]=useState<Memory|"new"|null>(null);
  const [evidence, setEvidence] = useState("");
  const [origin, setOrigin] = useState<string>();
  function EV(body:string, source?:string){setEvidence(body);setOrigin(source);}
  function returnToSource(tid:string){
    void navigate(async()=>{
      const row=await req("/turns/"+tid+"/origin");
      if(row.id!==chat?.id){
        if((input.trim()||selected.length) && !confirm("입력 중인 내용을 닫고 원래 대화로 이동할까요?"))return;
        if(!await work.departure())return;
        await load(row.id);
      }
      showSettings(null); EV("");
      requestAnimationFrame(()=>document.getElementById(tid)?.scrollIntoView({block:"center"}));
    });
  }
  const [workspace, setWorkspace] = useState("");
  function resetMemory(){setEditingMemory(null);MB("");}
  const [target, setTarget] = useState<string | null>(null);
  const stick = useRef(true);
  const sidebarButton = useRef<HTMLButtonElement>(null);
  const filePicker = useRef<HTMLInputElement>(null);
  const inputEl = useRef<HTMLTextAreaElement>(null),
    transcript = useRef<HTMLElement>(null);
  const [focusComposer, requestComposerFocus] = useState(false);
  const auth: Record<string,string> = hosted && demo?.workspace
    ? {"X-Galpi-Workspace":demo.workspace} : token && demo && !demo.enabled
    ? {Authorization: "Bearer " + token} : {};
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
  const req = async (path: string, method = "GET", body?: unknown, home = storage) => {
    const r = await fetch(apiFor(home) + path, {
      method,
      headers: {
        ...auth,
        "Content-Type": "application/json",
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!r.ok) {
      if (demo?.enabled && r.status === 429) throw Error("테스트 웹의 요청 한도에 도달했습니다. 저장된 대화와 예시는 계속 볼 수 있습니다.");
      if (r.status === 401) throw Error(hosted ? "로그인 시간이 지나거나 계정이 바뀌었습니다. 새로고침 후 다시 접속하세요." : "접속 정보를 확인해 주세요.");
      if (r.status === 409 && (path.includes("workspace") || path.startsWith("/decisions"))) {
        const {detail}=await r.json().catch(()=>({}));
        if (detail==="work_files_need_same_scope") throw Error("내 자료에서 이 대화에 첨부하거나 저장한 파일의 업무 범위를 먼저 맞춰 주세요.");
        if (detail==="linked_chat_requires_new_branch") throw Error("분기 또는 기억과 연결된 대화입니다. 업무를 바꾸려면 새 대화를 사용하세요.");
        throw Error("원문, 업무 연결 또는 이전 결정이 달라졌습니다. 목록을 확인하고 다시 선택하세요.");
      }
      if (r.status === 403) throw Error("이 작업에 필요한 권한을 확인해 주세요.");
      if (r.status === 404) throw Error("요청한 대화 또는 자료를 찾을 수 없습니다.");
      throw Error("요청을 완료하지 못했습니다 (" + r.status + "). 다시 시도해 주세요.");
    }
    return r.json();
  };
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
      if(chat && path==="/chats/"+chat.id+"/workspace")setChat(await req("/chats/"+chat.id));
      await refresh();
      setTarget(null);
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
    if(!hosted) {
      const rows=await chats();
      setList(rows);
      return rows;
    }
    const request=++sidebarEpoch.current;
    const response=await fetch("/work/sidebar", {method:change?"POST":"GET", cache:"no-store",
      headers:{...auth,"Content-Type":"application/json"},
      body:change?JSON.stringify({...change,version:navigation.version}):undefined});
    if(response.status===409 || response.status===404 && change){
      await syncList();
      throw Error("목록이 변경되어 다시 불러왔습니다. 항목을 확인한 뒤 다시 시도하세요.");
    }
    if(!response.ok)throw Error(response.status===401?"다시 로그인해 주세요.":"대화 목록을 가져오거나 변경할 수 없습니다.");
    const {chats:rows,...data}:Navigation & {chats:Chat[]}=await response.json();
    if(request===sidebarEpoch.current){
      setNavigation(data);
      setListState("ready");
      setList(rows);
      setChat(old=>{
        const item=old&&rows.find(r=>r.id===old.id);
        return old&&item&&old.title!==item.title ? {...old,title:item.title}:old;
      });
      setNewProject(id=>data.projects.some(p=>p.id===id)?id:undefined);
    }
    return rows;
  }
  function fetchList(){
    setListState("loading");
    const read=syncList();
    const request=sidebarEpoch.current;
    read.catch(()=>{if(request===sidebarEpoch.current)setListState("failed");});
  }
  function fetchLibrary(){
    const epoch=++libraryEpoch.current;
    setLibraryState("loading");
    Promise.all([req("/files"),req("/memories")]).then(([files,memories])=>{
      if(epoch!==libraryEpoch.current)return;
      setDocs(files);setMem(memories);setLibraryState("ready");
    }).catch(()=>{if(epoch===libraryEpoch.current)setLibraryState("failed");});
  }
  async function createChat(){
    const c=await req("/chats","POST");
    if(hosted&&newProject) {
      try {
        await syncList({action:"move",id:c.id,to:newProject});
        setNewProject(undefined);
      } catch {
        E("섹션에 넣지 못해 최근에 대화를 만들었습니다. 대화 메뉴에서 옮길 수 있습니다.");
      }
    }
    return c;
  }
  const refresh = async (home = storage) => {
    const [user, files, memories] = await Promise.all([
      req("/me", "GET", undefined, home),
      req("/files", "GET", undefined, home),
      req("/memories", "GET", undefined, home),
    ]);
    libraryEpoch.current++;
    setLibraryState("ready");
    if (home !== storage) { H(false); resetMemory(); }
    else if (!hosted && !me && user.direct_chat) H(!!user.personalize);
    setStorage(home);
    setMe(user);
    setDocs(files);
    setMem(memories);
  };
  function openSettings(page: "library" | "memories") {
    if (mobile) setMobileOpen(false);
    showSettings(page);
    // Another device or the overnight job can change memories between sends.
    if (page==="memories" && common) void navigate(async()=>{
      const [user,memories]=await Promise.all([req("/me"),req("/memories")]);
      setMe(user);
      setMem(memories);
    });
  }
  const load = async (id: string, home = storage) => {
    const got:Chat=await req("/chats/" + id, "GET", undefined, home);
    setNewProject(undefined);
    if (home !== storage) await refresh(home);
    if (hosted) choose(info(got.turns.at(-1)?.model)?.id ?? home);
    setChat(got);
    showExample(null);
    setMobileOpen(false);
    setTarget(null);
    setWorkspace("");
    select([]);
    I("");
    C(false);
    W(false);
    A(false);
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
  async function configure(signal?:AbortSignal) {
    const cfg=await fetch(hosted?"/work/session":"/api/demo",{signal,cache:"no-store"});
    if(!cfg.ok)throw Error("갈피에 연결할 수 없습니다.");
    const config:Demo=await cfg.json();
    if(hosted){
      sessionStorage.removeItem("galpi-text-only");
      config.enabled=false;
      if(config.workspace && !reader){
        const initial=preferredModel(config.modelCatalog);
        setStorage(initial);
        setModel(initial);
      }
      setGate(reader && config.accountLogin ? !config.archiveOpen : !config.workspace);
    } else if(config.enabled || config.archive) {
      let items=config.examples;
      if(config.archive){
        const r=await fetch("/api/demo/archive",{cache:"no-store",signal});
        if(r.ok){items=await r.json();setArchiveItems(items);}
        else {
          setGate(location.hash.startsWith("#example=")||sessionStorage.getItem("galpi-text-only")!=="1");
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

  function enterGuest() {
    sessionStorage.setItem("galpi-text-only", "1");
    setArchiveError("");
    setGate(false);
    showExample(null);
  }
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
  useEffect(() => {
    if (!hosted) return;
    const resume = (e: PageTransitionEvent) => { if(e.persisted) location.reload(); };
    const locked = (e: StorageEvent) => {
      if ((e.key === "galpi-lock" && (demo?.workspace || canRead)) ||
          (e.key === "galpi-archive-lock" && canRead)) location.reload();
    };
    window.addEventListener("pageshow",resume);
    window.addEventListener("storage",locked);
    return () => {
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
        const user:Me=await req("/me");
        if(location.hash==="#new")window.history.replaceState(null,"",location.pathname);
        setMe(user);
        fetchList();
        fetchLibrary();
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
    if (!me || !query) {
      setFound(null);
      return;
    }
    setFound(null);
    let valid = true;
    const timer = window.setTimeout(() => {
      chats("?q=" + encodeURIComponent(query))
        .then(rows => { if (valid) setFound(rows); })
        .catch(e => { if (valid) {setFound([]); E(String(e));} });
    }, 160);
    return () => { valid = false; window.clearTimeout(timer); };
  }, [query, !!me, list]);

  const visible = example || chat;
  const work=useDocuments({
    enabled:!!me?.onedit && demo?.enabled===false && !example, chat, common,
    writingFiles:{
      files:selected.flatMap(id=>filesById.get(id) ?? []),
      saved:docs.filter(d=>/-작성스킬\.md$/i.test(d.name) && (d.approved || d.pending) &&
        d.workspace!==null && (!d.workspace || d.workspace===(chat?.turns.at(-1)?.workspace||workspace).trim().toLowerCase())),
      home:hosted && storage && !common ? info(storage)?.name+" 자료함" : "내 자료함",
      workspace:chat?.turns.at(-1)?.workspace ?? workspace,
      originals:docs.filter(d=>/\.hwpx$/i.test(d.name) && ["extracted","partial"].includes(d.status)
        && (d.workspace==="" || d.workspace===(chat?.turns.at(-1)?.workspace ?? workspace).trim().toLowerCase())),
      prepareSummary:ids=>{
        if (selected.some(id=>!ids.includes(id)) &&
          !confirm("취합 목록에 없는 첨부는 이번 요약에서 제외할까요? 내 자료의 원본은 유지됩니다.")) return false;
        select([...ids]);
        setTarget(null);
        I(previous=>previous.trim() ? previous : "첨부한 부서별 제출본 전체를 바탕으로 주간업무보고 첫 쪽에 들어갈 요약을 한 쪽으로 작성해 줘.");
        return true;
      },
      keep:async file=>{const id=await fileUpload(file);await refresh();return id;},
      pending:navigating,
    },
    suggestDraft:()=>I(prev=>prev.trim() ? prev : "서식과 제출본을 비교해 다음 업무에도 쓸 작성 스킬을 만들어 줘."),
    auth:{apiRoot,headers:auth}, docs, issue:E, refresh,
    source:(turn,id)=>act(()=>see(turn,id)),
    ensureChat:async()=>{
      // Opening a document in a new thread should leave draft text and attachments intact.
      const c=await createChat();
      setChat(await req("/chats/"+c.id));
      await syncList();
      return c.id;
    }, download:saveBlob,
    focus:()=>requestComposerFocus(true),
    prepare:(keepTarget=false,openPane=true)=>{
      setMobileOpen(false);
      if (openPane) setCollapsed(true);
      if(!keepTarget)setTarget(null);
      W(false);C(false);showSettings(null);
    },
  });
  const empty = !example && !visible?.turns.length && !busy;
  const blocked = busy || navigating || signingIn || work.blocked;
  // Returning to this device can reveal a later turn from another browser.
  // Refresh data only. Never replay a send or reset the open editor/composer,
  // explicit target, file chips, unsent draft or chosen model.
  useEffect(()=>{
    if (!common || !session || blocked || uploading || example || gate) return;
    let valid=true, pending=false;
    async function resume() {
      if(document.visibilityState!=="visible" || pending) return;
      pending=true;
      const epoch=++libraryEpoch.current;
      try {
        const [rows,user,files,memories] = await Promise.all([
          syncList(), req("/me"), req("/files"), req("/memories")
        ]);
        if(!valid || libraryEpoch.current!==epoch) return;
        setMe(user); setDocs(files); setMem(memories); setLibraryState("ready");
        const remote=rows.find((r:Chat)=>r.id===chat?.id);
        if(!chat) return;
        if(!remote){
          E("다른 기기에서 이 대화가 삭제되었습니다. 입력 중인 내용은 남아 있습니다.");
          return;
        }
        if(remote.head===chat.head && chat.turns.at(-1)?.status!=="running") return;
        const update:Chat=await req("/chats/"+chat.id);
        if (!valid || libraryEpoch.current!==epoch) return;
        setChat(old=>old?.id===chat.id && old.head===chat.head ? update : old);
        if (update.head!==chat.head) E("다른 기기에서 이어 쓴 대화를 불러왔습니다. 전송 전에 새 답변을 확인하세요.");
      } catch(e) {
        if(valid) E(String(e));
      } finally { pending=false; }
    }
    document.addEventListener("visibilitychange", resume);
    return ()=>{valid=false;document.removeEventListener("visibilitychange",resume);};
  },[session,storage,common,chat?.id,chat?.head,blocked,uploading,example,gate]);
  const canPickSkill=work.enabled && !web && !correction && work.canPick;
  const slash=useSkillShortcuts(inputEl, canPickSkill && me && !blocked && !work.chooser ? work.auth : undefined,
    input, I, work.compose, ()=>work.choose("weekly"));
  // Selection capture temporarily disables the composer. Wait for React to
  // commit the enabled field and dismiss the picker before moving focus.
  useEffect(() => {
    if (!focusComposer || blocked) return;
    requestComposerFocus(false);
    inputEl.current?.focus();
  }, [focusComposer, blocked]);
  const sidebar = !reader && (mobile ? mobileOpen : !collapsed);
  const unavailable = (id: string) => {
    const file = filesById.get(id);
    return !file?.approved && !(directChat && file?.pending);
  };
  // A saved guide travels only with its visible selection. Unlinking leaves
  // the files the user personally attached untouched.
  const linked = work.writing?.fromLibrary;
  const outgoing = linked && !selected.includes(linked) ? [...selected,linked] : selected;
  const awaitingPermission = outgoing.some(unavailable);
  const canSend = !blocked && !!me && approvedForSend && !!input.trim() && !awaitingPermission && !work.needsGrant && !work.missingFile;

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
  useLayoutEffect(() => {
    const field = inputEl.current;
    if (!field) return;
    field.style.height = "auto";
    field.style.height = field.scrollHeight + "px";
  }, [input, example, busy, mobile]);
  useLayoutEffect(() => {
    if (example) {
      transcript.current?.scrollTo({top: 0});
      setShowDown(false);
    } else if (!busy) goToEnd();
  }, [chat?.id, example]);
  useLayoutEffect(() => {
    if (stick.current && !example) goToEnd();
  }, [live, busy, chat?.head, example, input, selected, target]);
  useEffect(() => {
    const change = () => { setMobile(mobileWidth.matches); setMobileOpen(false); };
    mobileWidth.addEventListener("change", change);
    return () => mobileWidth.removeEventListener("change", change);
  }, []);
  useEffect(() => {
    if (!demo || gate || (!demo.enabled && !me) || !!evidence || settings || help) return;
    const keys = (e: KeyboardEvent) => {
      if (e.isComposing) return;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if(!document.querySelector("dialog[open]"))setSearchOpen(true);
      }
    };
    window.addEventListener("keydown", keys);
    return () => window.removeEventListener("keydown", keys);
  }, [demo, gate, me, mobile, evidence, settings, help]);
  useLayoutEffect(() => {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
  }, [dark]);
  useEffect(() => {
    if (!copied) return;
    const timeout = window.setTimeout(() => setCopied(null), 1800);
    return () => window.clearTimeout(timeout);
  }, [copied]);
  async function send(
    id = chat?.id,
    parent = chat?.head ?? null,
    text = input,
    files = outgoing,
    scope = workspace,
    retry?: Turn,
    retryTarget: string | null = null,
  ) {
    if (!approvedForSend || !me || !text.trim() || busy || navigating) return;
    if (files.some(unavailable)) {
      E(directChat ? "사용이 차단됐거나 삭제된 자료입니다. 내 자료에서 확인해 주세요." :
        "첨부한 자료의 전송을 먼저 허용해 주세요.");
      return;
    }
    stick.current = true;
    B(true);
    P(text);
    L("");
    G("연결 중");
    R("");
    E("");
    try {
      if (!id) {
        const c = await createChat();
        id = c.id;
      }
      const edit = await work.beforeSend(id!,retry);
      const requestFiles = edit.context?.mode==="file" && work.current
        ? [...new Set([...files,work.current.id])]
        : edit.context?.mode==="form" || edit.context?.mode==="working"
          ? files.filter(id=>id!==edit.editor?.source) : files;
      const res = await fetch(apiRoot + "/chats/" + id + "/send", {
        method: "POST",
        headers: {
          ...auth,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          text,
          model: hosted ? model : undefined,
          parent,
          files:requestFiles,
          onedit:edit.context,
          writing_mode:web || correction ? undefined : edit.writingMode,
          approve: approvedForSend,
          use_attached: directChat && requestFiles.length ? true : undefined,
          ...(hosted ? {auto_tools: true} : {history: history && !web, web, correction}),
          workspace: !parent && !web ? scope.trim() || null : null,
          target: retry ? retryTarget : id === chat?.id ? target : null,
        }),
      });
      if (demo?.enabled && res.status === 429) throw Error("테스트 웹의 요청 한도에 도달했거나 다른 응답이 진행 중입니다.");
      if (!res.ok || !res.body) {
        const failure=await res.json().catch(()=>({}));
        if (failure.detail==="connected_source_unavailable") throw Error("현재 모델에서 이 자료의 외부 연결을 사용할 수 없습니다. 원래 모델과 업무를 확인하세요.");
        if (failure.detail==="previous_private") throw Error("이전 자료의 전송 범위가 다릅니다. 내 자료에서 두 모델의 공동 사용을 허용하거나 원래 모델을 선택하세요.");
        if (failure.detail==="target_unavailable") throw Error("참조할 답변을 사용할 수 없습니다. 현재 대화에서 다시 선택하세요.");
        if (failure.detail==="different_work_scope") throw Error("자료의 업무 범위가 다릅니다. 내 자료에서 해당 판본의 연결을 확인하세요.");
        if(edit.context) {
          if(typeof failure.detail==="string" && /^(editor_|form_)/.test(failure.detail))throw Error(failure.detail);
        }
        if (failure.detail==="refresh_chat" && common) throw Error("다른 기기에서 대화가 바뀌어 전송을 멈췄습니다. 최신 답변을 확인하고 다시 보내세요.");
        if (res.status === 409) throw Error("대화가 변경됐습니다. 목록에서 다시 열어 주세요.");
        if (res.status === 403) throw Error("자료와 메시지 전송 권한을 확인해 주세요.");
        throw Error("전송할 수 없습니다 (" + res.status + "). 입력 내용과 대화 설정을 확인해 주세요.");
      }
      work.accepted();
      const reader = res.body.getReader(),
        dec = new TextDecoder();
      let buf = "",
        proposal: WorkingEdit | undefined,
        doneSeen = false;
      while (true) {
        const v = await reader.read();
        if (v.done) break;
        buf += dec.decode(v.value, { stream: true });
        let p;
        while ((p = buf.indexOf("\n\n")) >= 0) {
          const frame = buf.slice(0, p);
          buf = buf.slice(p + 2);
          if (!frame.startsWith("data: ")) continue;
          const e = JSON.parse(frame.slice(6));
          if (e.type === "start") {
            R(e.value);
            G("응답 중");
          }
          if (e.type === "tool") G(e.value==="writing_method" ? "작성법 확인 중" : "도구 · " + e.value);
          if (e.type === "phase" && e.value === "policy_content") G("기획보고서 · 1/2 논리 구성과 초안 작성 중");
          if (e.type === "phase" && e.value === "policy_format") G("기획보고서 · 2/2 구성과 서식 정리 중");
          if (e.type === "retry") {
            L(e.value);
            G("출력 한도에 도달해 답변을 다시 생성 중");
          }
          if (e.type === "delta") {
            G("응답 중");
            L((old) => old + e.value);
          }
          if (e.type === "done") {
            doneSeen = true;
            if (e.value.documentProposal) proposal={turn:e.value.turn,target:e.value.documentProposal};
            if (e.value.status === "incomplete" && e.value.receipts?.some((r:{operation?:string})=>r.operation==="policy_format"))
              E("구성과 서식 정리를 완료하지 못했습니다. 1차 원고를 유지했습니다.");
            else if (e.value.error) E(e.value.error==="editor_changed" || edit.context?.mode==="form" || edit.context?.mode==="working"
                ? explain(Error(e.value.error)):e.value.error);
          }
        }
      }
      if (!doneSeen) throw Error("스트림이 끊겼습니다");
      const latest=await load(id!);
      // A delayed sidebar must not interfere with the current editor proposal.
      void syncList().catch(()=>setListState("failed"));
      try { await refresh(); } catch { E("대화는 저장됐지만 자료를 새로 불러오지 못했습니다."); }
      await work.afterSend(edit,latest.turns.at(-1),proposal);
    } catch (e) {
      E(work.attached?explain(e):String(e));
      if (id) {
        try {
          setChat(await req("/chats/" + id));
        } catch { /* Keep the last visible conversation and the original error. */ }
      }
    } finally {
      B(false);
      if (!mobile) requestAnimationFrame(() => {
        // The user may already be selecting the next passage while chat data refreshes.
        if (document.activeElement?.closest(".onedit-pane")) return;
        inputEl.current?.focus({preventScroll:true});
      });
      G("");
      P("");
      L("");
      R("");
    }
  }
  async function fork(t: Turn, regen: boolean) {
    const doc = t.receipts?.find(r => r.documentMode)?.documentMode;
    const pinned = doc === "edit" || doc === "ask" || doc === "working";
    if (regen && pinned) {
      // An editor pin belongs to one document revision in the original chat.
      if (((input && input !== t.question) || selected.length || target || work.attached) &&
          !confirm("입력 중인 내용과 자료 및 문서 선택을 이전 요청으로 바꿀까요?")) return;
      if (work.attached) work.unpin();
      setTarget(null);
      I(t.question);
      select(t.attachments);
      W(false);
      C(false);
      E(doc === "working" ? "최신 작업본을 연결해 다시 보내세요." : "최신 문서에서 필요한 부분을 다시 선택한 뒤 보내세요.");
      requestComposerFocus(true);
      return;
    }
    if (regen && !approvedForSend) {
      E("재생성할 내용을 모델에 전송하도록 먼저 승인하세요.");
      return;
    }
    if(!await work.departure())return;
    const c = await req("/chats/" + chat!.id + "/branch", "POST", {
      before: t.id,
    });
    const branch: Chat = await req("/chats/" + c.id);
    setTarget(c.target ?? null);
    setChat(branch);
    if (!branch.head) setWorkspace(t.workspace ?? "");
    await syncList();
    I(t.question);
    select(t.attachments);
    C(false);
    W(false);
    EV("");
    if (regen) await send(branch.id, branch.head, t.question, t.attachments, t.workspace, t, c.target ?? null);
    else {
      if (pinned) E("원래 문서의 선택은 새 분기로 이어지지 않습니다. 사용할 문서를 열고 범위를 다시 선택하세요.");
      requestAnimationFrame(() => inputEl.current?.focus());
    }
  }
  async function fileUpload(f: File) {
    const res = await fetch(apiRoot + "/files", {
      method: "POST",
      headers: {
        ...auth,
        "X-Filename": encodeURIComponent(f.name),
        "X-Reuse-Identical": "1",
      },
      body: f,
    });
    if (!res.ok) throw Error(res.status === 413 ? (me?.upload_bytes
      ? "문서 처리 한도(" + me.upload_bytes / 1048576 + "MiB)를 초과했습니다." : "파일 크기 제한을 초과했습니다.")
      : "파일 형식과 내용을 확인해 주세요 (" + res.status + ").");
    const { id } = await res.json();
    return id as string;
  }
  async function uploadBatch(files: File[]) {
    const added: string[] = [];
    const failures: string[] = [];
    for (const [index, file] of files.entries()) {
      setUploading("자료 등록 중 · " + (index + 1) + "/" + files.length);
      try {
        added.push(await fileUpload(file));
      } catch (err) {
        failures.push(file.name + " — " + String(err));
      }
    }
    try {
      await refresh();
    } catch (err) {
      failures.push("자료 목록 갱신 — " + String(err));
    }
    select((old) => [...new Set([...old, ...added])]);
    setUploading("");
    if (failures.length) E(failures.join("\n"));
  }
  async function fileDownload(d: Pick<Doc,"id" | "name">, archive = false) {
    const id = encodeURIComponent(d.id);
    const r = archive
      ? await fetch("/api/demo/archive/files/" + id, {cache:"no-store"})
      : await fetch(apiRoot + "/files/" + id + "/download", {headers: auth});
    if (archive && r.status === 401) {
      returnToEntry();
      setArchiveError("보관함 열람 시간이 지났습니다. 다시 접속해 주세요.");
      return;
    }
    if (!r.ok) throw Error("원본을 열 수 없습니다");
    saveBlob(await r.blob(), d.name);
  }
  async function see(turn: string, number: number) {
    const r: Ref = await req("/turns/" + turn + "/references/" + number);
    if ("excerpt" in r && typeof r.excerpt === "string") {
      const range=/^(?:question|answer):(\d+)-(\d+)$/.exec(r.location);
      const where=range ? (Number(range[1])+1)+"~"+range[2]+"자" : r.location;
      EV(r.title + " · " + where + "\n\n" + r.excerpt,r.source);
      return;
    }
    if (r.source.startsWith("https://") || r.source.startsWith("http://")) {
      window.open(r.source, "_blank", "noopener,noreferrer");
      return;
    }
    if (r.source.startsWith("D")) {
      let start = 1;
      while (true) {
        const rows = await req(
          "/files/" + r.source + "/passages?start=" + start,
        );
        const matches =
          r.location === "file"
            ? rows
            : rows.filter((b: { loc: string }) => b.loc === r.location);
        if (matches.length) {
          EV(
            r.title +
              " · " +
              r.location +
              "\n\n" +
              matches
                .map(
                  (b: { loc: string; body: string }) => b.loc + "  " + b.body,
                )
                .join("\n"),r.source,
          );
          return;
        }
        if (rows.length < 100) break;
        start += 100;
      }
    } else if (r.source.startsWith("M")) {
      const m = mem.find((x) => x.id === r.source);
      if (m) {
        EV((m.scope==="global"?"공통":m.scope||"해당 업무")+"\n"+m.body,m.source);
        return;
      }
    } else {
      const row = await req("/turns/" + r.source);
      EV(r.location === "question" ? row.question : r.location === "answer" ? row.answer : row.question + "\n\n" + row.answer,r.source);
      return;
    }
    EV("현재 조회 가능한 본문이 없습니다.");
  }

  async function logout(){
        if(!await work.departure())return;
        if (hosted) {
          void act(async () => {
            const result = reader && demo?.accountLogin
              ? await fetch("/api/demo/archive/lock", {method:"POST",redirect:"error"})
              : await fetch("/work/session", {method:"DELETE", headers:auth, redirect:"error"});
            if (!result.ok && result.status!==401) throw Error("로그아웃을 완료하지 못했습니다.");
            localStorage.setItem(reader && demo?.accountLogin ? "galpi-archive-lock" : "galpi-lock", String(Date.now()));
            window.history.replaceState(null, "", "/");
            location.reload();
          });
          return;
        }
        sessionStorage.removeItem("chatnext");location.reload();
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
      <p role={error ? "alert" : "status"}>{error || "대화를 불러오는 중…"}</p>
      {error && <button className="secondary" onClick={() => location.reload()}>다시 연결</button>}
    </main>;
  if (hosted && demo.accountLogin && !reader && (gate || !me))
    return <AccountEntry previous={demo.previous} delivery={demo.delivery} initialError={archiveError}
      connected={async()=>{
        if (!(await configure()).workspace) throw Error();
        localStorage.setItem("galpi-lock", String(Date.now()));
      }}/>;
  if (gate || (!reader && !demo.enabled && !me))
    return <Entry archive={!!demo.archive} readerOnly={reader && demo.accountLogin} pending={archiveBusy || signingIn}
      error={gate ? archiveError : error.replace(/^Error: /,"")}
      submit={gate || hosted ? unlockArchive : code => { E(""); key(code); }} guest={enterGuest}/>;

  function changeModel(next: string) {
    if (blocked || uploading || !info(next) || next === model) return;
    if (common && me?.commonModels?.includes(next)) return choose(next);
    if (!chat && !selected.length && !work.attached && storage !== next) {
      // Only a blank composer may change its default library.
      void navigate(async () => { await refresh(next); choose(next); });
    } else choose(next);
  }
  async function startChat(project?:{id:string;title:string}) {
    if(!await work.departure())return;
    setMobileOpen(false);
    Q("");
    E("");
    if (!demo!.enabled) {
      showExample(null);
      if (hosted) {
        // Create the next chat on send or when a document needs a stable ID.
        return navigate(async () => {
          if (model !== storage && !common) await refresh(model);
          setChat(null); setTarget(null); setWorkspace(""); select([]);setNewProject(project?.id);
          I(""); C(false); W(false); A(false); requestComposerFocus(true);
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
    setTarget(null);
    I("");
    A(false);
    requestAnimationFrame(() => inputEl.current?.focus());
  }
  async function openChat(row:Chat){
    Q("");setSearchOpen(false);setMobileOpen(false);
    if(row.id===chat?.id) showExample(null);
    else if(await work.departure())void navigate(()=>load(row.id,row.storage));
  }
  async function removeChat(row:Chat) {
    const current=chat?.id===row.id;
    if(!window.confirm("이 대화를 삭제할까요? 다른 분기에서 사용하는 이전 메시지는 그 분기에 보존됩니다."))return;
    if(current&&!await work.departure())return;
    void navigate(async()=>{
      await req("/chats/"+row.id,"DELETE",undefined,row.storage);
      if(current){
        setChat(null);setTarget(null);setWorkspace("");select([]);
        I("");A(false);C(false);W(false);
        if(hosted&&storage!==model)await refresh(model);
      }
      await syncList();
    });
  }
  function permit(id: string, enabled: boolean) {
    return navigate(async () => {
      await req("/files/" + id + "/permission", "PUT", {enabled});
      await refresh();
    });
  }
  // Read-only evaluation pages can be unlocked without a personal model catalog.
  const currentModel = hosted ? info(model)?.name ?? "" : modelName(me?.provider);
  const supportsWeb = hosted ? !!info(model)?.web : me?.provider === "openai/gpt-6-luna";
  const label = example
    ? sections.find(([k]) => groupOf(example) === k)?.[1].split(" · ")[0] ?? "예시 대화"
    : currentModel;
  const scopeLabel = !chat?.head && !web && workspace.trim();
  const showHistory = history && !threadOnly && !directChat;
  const enabledOptions = !!(showHistory || web || correction || scopeLabel);
  const blockedWeb = work.attached || !!chat?.head || !!selected.length || showHistory || !supportsWeb;
  const showHelp = () => setHelp(true);
  const notice = error && <div className="error-banner" role="alert">
    <span>{error.replace(/^Error: /,"")}</span>
    <button className="icon-btn" aria-label="알림 닫기" onClick={() => E("")}><Icon name="cross" size={17}/></button>
  </div>;
  const toggleList = <button ref={sidebarButton} className="icon-btn list-open"
      aria-label="대화 목록" title="대화 목록" aria-controls="chat-sidebar" aria-expanded={sidebar}
      onClick={() => { if (mobile) setMobileOpen(true); else setCollapsed(false); }}><Icon name="panel" size={21}/></button>;
  return <div className={demo.enabled ? "shell preview" : work.visible ? "shell with-document" : "shell"}>
    {mobile && sidebar && <div className="scrim" onClick={closeSidebar}/>}
    {sidebar && <Sidebar
      demo={demo} me={me} list={list} visible={visible?.id} blocked={blocked}
      archive={archiveItems} logout={logout} search={()=>setSearchOpen(true)}
      navigation={navigation} listState={listState} reload={fetchList}
      change={change=>void navigate(()=>syncList(change))} remove={removeChat}
      dark={dark} theme={switchTheme}
      unlock={returnToEntry}
      lock={() => navigate(async () => {
        await req("/demo/archive/lock", "POST");
        returnToEntry();
      })}
      show={async item => { if (await work.departure()) showExample(item); }}
      load={openChat} start={startChat} settings={openSettings} close={closeSidebar}
      mobile={mobile} help={showHelp}
    />}
    <main className={"workspace" + (empty ? " landing" : "")} inert={mobile && sidebar}
      aria-hidden={mobile && sidebar ? true : undefined}>
      <header className="topbar">
        {reader ? <button className="to-summary" onClick={()=>showExample(null)}>← {example?.kind==="reference"?"정답지 대화":"답변 비교"}</button> : (!sidebar || mobile) && toggleList}
        {!reader && !sidebar && !empty && <button className="icon-btn quick-new" title="새 대화" aria-label="새 대화" disabled={blocked} onClick={()=>startChat()}><Icon name="compose"/></button>}
        <div className="page-title">
          <span title={example ? exampleTitle(example) : visible?.title}>{example ? exampleTitle(example) : empty ? navigation.projects.find(f=>f.id===newProject)?.title ?? (sidebar && !mobile ? "새 대화" : "갈피") : visible?.title || "새 대화"}</span>
          {demo.enabled && empty && <small className="preview-tag">체험판</small>}
        </div>
        {example && example.turns.length > 1 && <select className="turn-picker" aria-label="대화 턴으로 이동" key={example.id}
          defaultValue="" onChange={e => document.getElementById(e.target.value)?.scrollIntoView({block: "start"})}>
          <option value="" disabled>질문 이동</option>
          {example.turns.map((t,i) => <option key={t.id} value={t.id}>{i + 1}. {t.question.split("\n")[0].slice(0,72)}</option>)}
        </select>}
        <div className="top-actions">
          {work.enabled&&<button className="icon-btn editor-toggle" disabled={blocked||web}
            aria-expanded={work.visible} onClick={work.toggle} aria-label={work.visible?"온편집 숨기기":"온편집 열기"}
            title={work.visible?"온편집 숨기기":"온편집 열기"}>
            <Icon name="editor" size={22}/>{work.editor?.state?.dirty&&<i/>}
          </button>}
        </div>
      </header>
      {!empty && <div className="reader">
        <section className="transcript" aria-label="대화 내용" ref={transcript} tabIndex={0}
          onScroll={e => {
            const el = e.currentTarget;
            stick.current = el.scrollHeight - el.scrollTop - el.clientHeight <= 48;
            setShowDown(!stick.current && !example);
          }}>
          <div className="column">
            {example && <div className="example-intro">
              <span className="badge"><Icon name="book" size={15}/>{example.kind ? "보관 대화" : "예시 대화"} · 읽기 전용</span>
              <p>{example.kind ? example.subtitle?.replace(/\bLuna XHigh\b/g,"GPT-6 Luna") : "합성 자료를 사용한 실제 GPT-6 Luna 대화"}</p>
              {example.documents?.map(doc =>
                <button className="document" key={doc.name} onClick={() => EV(doc.name + "\n\n" + doc.text)}>
                  <Icon name="file" size={16}/>{doc.name} · 원문 보기
                </button>)}
            </div>}
            {visible?.turns.map((t,index) => <Message key={t.id} turn={t} index={index}
              author={hosted && !example ? info(t.model)?.name ?? "이전 모델" : label}
              memories={directChat && !example && !threadOnly ? () => openSettings("memories") : undefined}
              docs={docs} readOnly={!!example} archiveFiles={example?.kind === "reference"}
              copied={copied === t.id} blocked={blocked} canRefer={!web && !correction && !work.attached}
              documentActions={work.enabled && !example && t.status==="completed" && !!t.answer &&
                <DocumentActions turn={t} docs={work} disabled={blocked||web}/>}
              download={(d,archive) => act(() => fileDownload(d, archive))}
              source={i => {
                const r = t.refs[i];
                if (example) EV(r.title + " · " + r.location + "\n\n" + (r.excerpt || ""));
                else act(() => see(t.id, i+1));
              }}
              showText={EV}
              save={answer => saveBlob(new Blob([answer], {type:"text/markdown;charset=utf-8"}), "답변.md")}
              copy={answer => act(async () => {
                await navigator.clipboard.writeText(answer);
                setCopied(t.id);
              })}
              fork={regen => {if(work.attached)E("문서 선택을 해제하고 다시 시도하세요.");else void navigate(() => fork(t,regen));}}
              target={() => {setTarget(t.id);inputEl.current?.focus();}}/>)}
            {busy && (!rid || chat?.head !== rid) && <article>
              <div className="from-user"><p className="question">{pending}</p></div>
              <div className="author"><Brand size={22}/>{label}
                <span className="progress" role="status">{progress}</span>
              </div>
              <Body text={live}/>
            </article>}
          </div>
        </section>
        {showDown && !example && <button className="to-end icon-btn" onClick={goToEnd} title="맨 아래로" aria-label="맨 아래로">
          <Icon name="bottom" size={18}/>
        </button>}
      </div>}
      {example ? <div className="example-footer column">
        {notice}
        {reader ? <a className="to-summary" href="/model-assessment/">모델 종합평가로 돌아가기</a>:
          <button className="primary" onClick={()=>startChat()}><Icon name="compose" size={17}/>새 대화 시작</button>}
      </div> : <div className="composer-area">
        <div className="column">
          {empty && <div className="welcome">
            <WelcomeBook/>
            <h1>무엇을 도와드릴까요?</h1>
          </div>}
          {!settings && notice}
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
              {(!!outgoing.length || !!uploading) && <div className="uploads" aria-label="선택한 첨부 자료">
              {outgoing.map(id => {
                const d = filesById.get(id);
                return <div className="upload" key={id}>
                  <Icon name="file" size={18}/>
                  {d ? <>
                    <span title={d.name + " · v" + d.version}>{d.name}</span>
                    <small className={"state " + d.status}>{fileStatus[d.status] ?? d.status}</small>
                    {directChat ? unavailable(id) &&
                      <button className="needs-approval" disabled={blocked} onClick={() => showSettings("library")}>
                        사용 차단됨
                      </button> : <label className={d.approved ? "" : "needs-approval"}>
                      <input type="checkbox" checked={!!d.approved} disabled={blocked}
                        onChange={e => permit(id, e.target.checked)} aria-label="이 자료 모델 전송 허용"/>
                      전송 허용
                    </label>}
                  </> : <span>자료를 불러올 수 없습니다.</span>}
                  <button className="icon-btn" aria-label="제외" title="첨부에서 제외" disabled={blocked}
                    onClick={() => { if (id===linked) work.unpin(); select(selected.filter(k => k !== id)); }}>
                    <Icon name="cross" size={17}/></button>
                </div>;
              })}
              {work.enabled && work.canPick && work.writingFiles.files.filter(f=>/\.hwpx$/i.test(f.name)).length>=2 &&
                <button type="button" className="secondary" disabled={blocked} onClick={()=>work.choose("weekly")}>주간업무보고 취합</button>}
              {uploading && <span role="status">{uploading}</span>}
            </div>}
            {work.enabled&&<SelectionCard d={work} disabled={blocked} settings={()=>showSettings("library")}/>}
            {enabledOptions && <div className="active-tools" role="group" aria-label="적용 중인 도구">
              {showHistory && <button disabled={blocked} aria-label="과거 대화 검색 끄기" onClick={() => {H(false); setTarget(null);}}>과거 대화 검색<Icon name="cross" size={14}/></button>}
              {web && <button disabled={blocked} aria-label="공개 웹 검색 끄기" onClick={() => W(false)}>공개 웹 검색<Icon name="cross" size={14}/></button>}
              {correction && <button disabled={blocked} aria-label="정정 모드 끄기" onClick={() => C(false)}>정정·맥락 재구성<Icon name="cross" size={14}/></button>}
              {scopeLabel && <button disabled={blocked} aria-label="업무 범위 해제" onClick={() => setWorkspace("")}><span>업무 범위 · {scopeLabel}</span><Icon name="cross" size={14}/></button>}
            </div>}
            {target && <button disabled={blocked} className="target" onClick={() => setTarget(null)}>
              <Icon name="quote" size={16}/><span>참조 해제 · {chat?.turns.find(t => t.id === target)?.question.slice(0,45)}</span><Icon name="cross" size={17}/>
            </button>}
            {slash.menu}
            <textarea disabled={blocked || !me} ref={inputEl} aria-label="메시지" rows={1} {...slash.aria}
              value={busy ? "" : input} onChange={e => slash.update(e.target.value)}
              placeholder={busy ? "답변을 작성하고 있습니다…" : work.editor?.pin?.mode==="edit" ? "이 부분을 어떻게 바꿀까요?" :
                work.editor?.pin?.mode==="ask" ? "선택한 부분에서 무엇이 궁금하세요?" :
                work.writing ? "이번에 작성할 범위와 자료를 알려주세요" :
                work.intent==="report" ? "어떤 공공보고서를 만들까요?" : work.intent==="compose" ? "어떤 한글 문서를 만들까요?" : empty ? "갈피에게 물어보세요" : "이어서 질문하세요"}
              maxLength={demo.enabled ? 8000 : undefined}
              onKeyDown={e => {
                if (e.nativeEvent.isComposing || e.keyCode === 229 || slash.key(e) || e.key !== "Enter" || e.shiftKey || e.altKey) return;
                if (!e.ctrlKey && !e.metaKey && window.matchMedia("(pointer: coarse)").matches) return;
                if (canSend && !e.repeat) {e.preventDefault();send();}
              }}
            />
            <div className={directChat ? "toolbar direct" : "toolbar"}>
              {!demo.enabled && <>
                <input type="file" ref={filePicker} hidden multiple disabled={blocked || web}
                  onChange={e => {
                    const files = Array.from(e.currentTarget.files ?? []);
                    e.currentTarget.value = "";
                    if (files.length) navigate(() => uploadBatch(files));
                  }}/>
                <button className="icon-btn attach" title={web ? "공개 웹 검색 사용 중에는 첨부할 수 없습니다" : "첨부 및 자료"}
                  aria-label="첨부" aria-expanded={!!adding} disabled={blocked || web}
                  onClick={e=>addMenu(adding?null:e.currentTarget)}><Icon name="plus" size={22}/></button>
                {adding&&<Popover anchor={adding} close={()=>addMenu(null)} label="첨부 및 자료">
                  <button onClick={()=>filePicker.current?.click()}><Icon name="clip"/>파일 첨부</button>
                  <button onClick={()=>showSettings("library")}><Icon name="folder"/>내 자료에서 선택</button>
                  {work.enabled && <button onClick={()=>work.choose(true)}><Icon name="editor"/>한글 문서 열기</button>}
                </Popover>}
              </>}
              {canPickSkill &&
                <button className="writing-trigger" aria-label="작성 스킬" aria-haspopup="dialog"
                  disabled={blocked} title="이번 요청의 작성법 선택" onClick={work.pickSkill}>
                  <Icon name="book" size={16}/><span>스킬</span><small>{work.writing ? "직접" : work.off ? "끔" : "자동"}</small>
                </button>}
              {hosted ? <label className="model work-model" title="다음 답변에 사용할 모델">
                <select aria-label="대화 모델" value={model} disabled={blocked || !!uploading}
                  onChange={e => changeModel(e.currentTarget.value)}>
                  {catalog.map(m => <option key={m.id} value={m.id}>{m.name}</option>)}
                </select><Icon name="down" size={14}/>
              </label> : <span className="model" title={currentModel}>
                <Brand size={18}/>{directChat ? <span>{currentModel}</span> : currentModel}
              </span>}
              {!demo.enabled && !directChat && <label className="consent"><input type="checkbox" disabled={blocked}
                checked={approve} onChange={e => A(e.target.checked)}/>모델 전송 승인</label>}
              {demo.enabled && input.length > 6400 && <small className="counter">{input.length.toLocaleString()} / 8,000</small>}
              {busy ? <button className="send stop" aria-label="중지" title="중지" disabled={!rid}
                onClick={() => act(() => req("/runs/" + rid + "/stop", "POST"))}><Icon name="stop" size={18}/></button>
              : <button className="send primary" disabled={!canSend} aria-label="전송"
                title={awaitingPermission ? directChat ? "차단된 자료를 확인하세요" : "첨부 전송을 허용해 주세요" :
                  !approvedForSend ? "모델 전송 승인이 필요합니다" : "전송"}
                onClick={() => send()}><Icon name="send" size={21}/></button>}
            </div>
          </div>
          {empty && demo.enabled && !demo.archive && <div className="example-cards">
            {demo.examples.map(item => <button key={item.id} onClick={() => showExample(item)}>
              <b>{item.title}</b><span>{item.subtitle}</span>
            </button>)}
          </div>}
        </div>
      </div>}
      {!example && <footer className="bottom-note">
        {demo.enabled ? <><Icon name="shield" size={15}/>공개 체험에서는 개인정보나 비공개 자료를 입력하지 마세요.</>
          : hosted ? <>{info(model)!.service}에 {threadOnly
            ? "이번 대화와 첨부만 보냅니다. 다른 대화와 개인 기억은 제외됩니다."
            : common ? "다음 전송 시 대화와 허용한 자료·기억만 전달합니다."
            : chat?.head && chat.turns.at(-1)?.model !== model
              ? "다음 전송부터 이 대화와 허용된 첨부가 전달됩니다."
              : "전송 가능한 자료만 사용하세요."}</>
          : directChat && (outgoing.length || work.intent==="file") ? "함께 보낸 파일은 내 다른 대화에서도 검색할 수 있습니다."
          : <>{!directChat && <span>{currentModel} · </span>}중요한 내용은 원문과 함께 확인하세요.</>}
      </footer>}
    </main>
    <Documents d={work} busy={busy||navigating}/>
    {searchOpen&&<Modal title="대화 검색" variant="chat-search" close={()=>{Q("");setSearchOpen(false);}}>
      <div className="panel-body">
        <label className="search-field"><Icon name="search"/>
          <input data-initial-focus id="chat-search" type="search" value={query} onChange={e=>Q(e.target.value)}
            aria-label="대화 검색" placeholder="제목이나 대화 내용 검색" autoComplete="off"
            onKeyDown={e=>{if(e.key==="Enter"&&!e.nativeEvent.isComposing&&found?.length&&!blocked)openChat(found[0]);}}/>
        </label>
        <p role="status">{query?found?found.length?"검색 결과 "+found.length+"건":"일치하는 대화가 없습니다.":"검색 중…":"최근 대화"}</p>
        {(query?found??[]:[...list].sort((a,b)=>(b.updated??0)-(a.updated??0))).map(c=>
          <button key={c.id} disabled={blocked} className="chat-row" onClick={()=>openChat(c)}>
            <Icon name="chat" size={17}/><span>{c.title}</span>
          </button>)}
      </div>
    </Modal>}
    {help && <Modal title="사용 안내" close={() => setHelp(false)} variant="help">
      <div className="panel-body">
        <h3>{currentModel}</h3>
        {common && <p>같은 계정의 대화와 자료는 다른 기기에서도 열 수 있습니다. 모델을 바꾸면 다음 질문부터 선택한 모델이 허용된 자료와 관련 대화를 참고합니다. 내 자료에서 파일 사용을 차단하거나 개인화에서 기억 설정을 바꿀 수 있습니다.</p>}
        {hosted && !common && !demo.enabled && <p>대화 중 모델을 바꾸면 다음 전송부터 선택한 모델이 답합니다. 이전 답변과 열어 둔 문서는 유지됩니다. 다른 모델에는 현재 대화의 문답과 허용된 첨부만 공유합니다. 과거 대화 검색과 개인 기억은 대화를 시작한 모델에서 사용할 수 있습니다. 내 작업은 이 브라우저에서 이어집니다. 쿠키를 지우기 전에 필요한 문서를 내려받으세요.</p>}
        <p>{demo.enabled
          ? "공개 체험에서는 텍스트만 사용할 수 있습니다. 전송하면 질문과 현재 대화 맥락이 모델에 전달됩니다. 개인정보나 비공개 자료는 입력하지 마세요."
          : directChat ? "전송을 누르면 질문, 대화 맥락과 함께 보낸 자료가 현재 모델에 전달됩니다. 파일만 올리거나 저장하면 모델에 전달되지 않습니다. 내 자료에서 파일별 사용을 차단할 수 있습니다."
          : "모델 전송을 승인하면 질문, 대화 맥락과 허용한 자료의 내용이 현재 모델에 전달됩니다. 각 파일의 전송 권한은 내 자료에서 바꿀 수 있습니다."}</p>
        {demo.archive && <>
          <h3>보관 대화</h3>
          <p>{demo.accountLogin ? "모델 종합평가에 있는 정답지 대화와 답변 비교는 별도 열람 코드로 엽니다. 개인 계정에서 로그아웃하면 평가 자료도 잠깁니다."
            : hosted ? "왼쪽 아래 모델 종합평가에서 정답지 대화와 답변 비교를 열 수 있습니다. 로그아웃하면 보관 대화와 내 작업이 함께 잠깁니다."
            : archiveItems ? "사이드바에서 모델을 선택해 이전 답변을 읽을 수 있습니다. 대화 목록을 잠그면 첫 화면으로 돌아갑니다."
            : "첫 화면에서 열람 코드로 보관 대화를 열 수 있습니다. 왼쪽의 대화 보관함을 누르면 첫 화면으로 돌아갑니다."}</p>
        </>}
        {!demo.enabled && <>
          <h3>갈피와 대화하기</h3>
          <p>허용한 자료는 파일명을 몰라도 내용으로 물어볼 수 있습니다. 답변 아래의 출처를 누르면 해당 원문을 확인할 수 있습니다.</p>
          <p>이전 답변을 지정해 수정하려면 답변 참조를 누르세요. 질문을 고쳐 새 대화를 만들면 원래 대화는 그대로 남습니다.</p>
          <h3>자료 검색과 정정</h3>
          {hosted ? <>
            <p>{common ? "개인화를 켜면 두 모델로 나눈 다른 대화와 허용된 자료를 함께 찾습니다. 답변 아래 ‘이전 자료’에서 원래 대화와 파일을 확인하세요. 섹션을 옮겨도 검색 범위는 바뀌지 않습니다." :
            "갈피가 필요할 때 허용된 자료를 검색합니다. 개인화를 켜면 같은 업무 범위에서 이 모델로 나눈 다른 대화도 찾을 수 있습니다."} 바로잡을 내용은 대화에 그대로 적으세요.</p>
            <p>{supportsWeb ? "현재 모델은 새 대화의 첫 질문만 전달되는 경우 공개 웹도 검색할 수 있습니다. 첨부나 저장 자료, 기억이 함께 전달되면 웹 검색을 사용하지 않습니다." : "현재 모델은 공개 웹 검색을 지원하지 않습니다."}</p>
          </> : <p>과거 대화 검색과 공개 웹 검색 설정은 내 자료에서 바꿀 수 있습니다.</p>}
          <p>왼쪽 아래 내 대화에서 자료와 개인화를 관리할 수 있습니다. 대화를 끌어 옮기거나 대화 메뉴에서 고정하고 이름을 바꿀 수 있습니다.</p>
        </>}
        <h3>키보드 단축키</h3>
        <dl className="shortcuts">
          <dt>대화 검색</dt><dd><kbd>{shortcut} K</kbd></dd>
          {work.enabled && <><dt>입력창 첫 글자로 스킬 선택</dt><dd><kbd>/</kbd></dd></>}
          <dt>메시지 전송</dt><dd><kbd>Enter</kbd></dd>
          <dt>줄 바꿈</dt><dd><kbd>Shift Enter</kbd></dd>
          <dt>창 닫기</dt><dd><kbd>Esc</kbd></dd>
        </dl>
        <p>터치 기기에서는 전송 버튼을 눌러 메시지를 보냅니다.</p>
      </div>
    </Modal>}
    {settings && me && !demo.enabled && <Modal title={settings==="library"?"내 자료":"개인화"}
      close={()=>{resetMemory();showSettings(null);}} variant={"settings "+settings}>
      <div className="panel-body" key={settings}>
        {notice}
        {me.previousPrivate && <div className="data-row">
          <b>이전 모델별 자료</b>
          <p>통합 전 대화·자료·기억은 기존 모델에서만 사용합니다. 공동 사용을 허용해도 차단한 파일과 철회한 기억은 제외됩니다.</p>
          <button className="secondary" disabled={blocked} onClick={()=>{
            if(confirm("기존에 허용한 대화·자료·기억을 다음 질문부터 Solar Mini와 GPT-6 Luna가 함께 사용하도록 할까요?"))
              void navigate(async()=>{await req("/account/share-previous","POST"); await refresh();});
          }}>두 모델에서 함께 사용</button>
        </div>}
        {libraryState==="loading" ? <p role="status">목록을 불러오는 중…</p>
        : libraryState==="failed" ? <p role="alert">목록을 불러오지 못했습니다. <button className="secondary" onClick={fetchLibrary}>다시 시도</button></p>
        : settings === "library" ? <section id="library">
          {me.workspaces && <Discovery disabled={blocked} spaces={me.workspaces} save={saveLink}/>}
          {!chat?.head && !web ? <details className="work-detail"><summary>현재 업무 범위 · {workspace||"기본 자료함"}</summary><label className="workspace-field">업무 범위
            <input list="work-spaces" disabled={blocked} value={workspace} onChange={e => setWorkspace(e.currentTarget.value)} placeholder="기본 범위"/>
            {me.workspaces && <small>비워 두면 기본 자료함과 직접 허용한 업무를 검색합니다.</small>}
          </label></details> : chat && me.workspaces && !web ?
            <ChatScope key={"scope:"+chat.id+":"+chat.turns.at(-1)?.workspace} chat={chat} disabled={blocked||!!work.editor}
              save={saveLink}/> : chat?.turns.at(-1)?.workspace && <p>현재 업무 범위 · {chat.turns.at(-1)?.workspace}</p>}
          <div className="library-add">
            <button className="secondary" disabled={blocked||web} onClick={()=>filePicker.current?.click()}>
              <Icon name="plus" size={16}/>파일 첨부</button>
            <span>자료 {docs.length}개</span>
          </div>
          <p>{common ? "두 모델이 함께 쓰는 개인 자료함입니다. 사용을 차단한 파일은 모델에 보내지 않습니다." : hosted ? <>이 대화의 자료함은 {info(storage)?.name}에 연결되어 있습니다. 다른 모델로 전환해 보낸 새 파일은 이 대화에서만 사용합니다.</> : directChat ? "함께 전송한 파일은 내 다른 대화에서도 검색할 수 있습니다. 사용을 차단해도 원본은 보관됩니다." :
            docs.length ? "전송을 허용한 자료는 다른 대화에서도 검색할 수 있습니다." : "대화에 첨부한 자료가 여기에 표시됩니다."}</p>
          {common && <>
            <div className="account-files">
              <input type="search" aria-label="파일명 또는 본문 검색" placeholder="파일명 또는 본문 검색" maxLength={256}
                value={fileQuery} onChange={e=>findFile(e.currentTarget.value)}/>
              <label><input type="checkbox" checked={newestOnly} onChange={e=>onlyLatest(e.target.checked)}/> 최신 판본만</label>
            </div>
            {indexError ? <p role="alert">본문 검색과 색인 상태를 확인할 수 없어 전체 목록을 표시합니다.</p>
              : fileIndex && !foundDocs.length && !!docs.length ? <p>일치하는 자료가 없습니다.</p> : null}
          </>}
          {foundDocs.map(d => (
            <div key={d.id} className="data-row">
              <b>{d.name}</b> <small>v{d.version} · {fileStatus[d.status] ?? d.status}</small>
              {common && <small className="account-index">
                {fileIndex?.has(d.id) && (()=>{
                  const row=fileIndex.get(d.id)!;
                  return <>
                    {row.origin && info(row.origin)?.name+" 원본 · "}
                    {row.editions>1 && (row.newest===d.id?"최신 판본 · ":"이전 판본 · ")}
                    {!row.total?"본문 색인 없음":row.ready===row.total?"키워드·의미 검색":row.ready?
                      "의미 색인 "+row.ready+"/"+row.total:"키워드 검색"} · {row.total}개 구간
                    {row.model && " · "+info(row.model)?.name+"만 허용"}
                    {" · "}
                  </>;
                })()}
                {d.pending?"첨부 시 사용":d.approved?"자동 참조 허용":"모델 사용 차단"}
              </small>}
              <small className="warnings">{JSON.parse(d.warnings).join(", ")}</small>
              {me.workspaces && <FileScope key={d.workspace} doc={d} save={saveLink} disabled={blocked||!!work.editor}/>}
              <div className="data-actions">
                {common && d.pending && <button disabled={blocked} onClick={()=>permit(d.id,true)}>자동 참조 허용</button>}
                {directChat ? <button disabled={blocked} onClick={() => permit(d.id, unavailable(d.id))}>
                  {unavailable(d.id) ? "사용 차단 해제" : "대화에서 사용 차단"}
                </button> : <label><input type="checkbox" checked={!!d.approved} disabled={blocked}
                  onChange={e => permit(d.id,e.target.checked)}/>전송 허용</label>}
                <button disabled={blocked || web || selected.includes(d.id)} onClick={() => {
                  select(old => [...new Set([...old,d.id])]);
                }}>{selected.includes(d.id) ? "첨부됨" : "대화에 첨부"}</button>
                <button onClick={() => act(() => fileDownload(d))}>원본 다운로드</button>
                {work.enabled&&/\.hwpx?$/i.test(d.name)&&
                  <button disabled={blocked||web} onClick={()=>void work.open(d)}>온편집에서 열기</button>}
                <button className="danger" disabled={blocked} onClick={() => {
                  if (window.confirm("이 자료를 삭제할까요? 이전 대화에서도 원본을 열 수 없게 됩니다.")) navigate(async () => {
                    await req("/files/" + d.id, "DELETE");
                    select(old => old.filter(id => id !== d.id));
                    await refresh();
                  });
                }}>자료 삭제</button>
              </div>
            </div>
          ))}
        </section> : <section id="memories">
          {common && demo.email && demo.workspace && <RecoveryCode key={demo.workspace}
            trusted={!!demo.signupDevice} email={demo.email} workspace={demo.workspace}/>} 
          {!hosted && <div className="chat-preferences">
            <label><input type="checkbox" checked={history && !web} disabled={blocked || web}
              onChange={e => {H(e.target.checked); setTarget(null);}}/>과거 대화 검색</label>
            <label><input type="checkbox" checked={web} disabled={blockedWeb || blocked}
              onChange={e => W(e.target.checked)}/>공개 웹 검색 허용</label>
            {blockedWeb && <small>{supportsWeb ?
              "첨부와 과거 대화 검색이 없는 새 대화에서 사용할 수 있습니다." : "현재 모델은 웹 검색을 지원하지 않습니다."}</small>}
            <label><input type="checkbox" checked={correction} disabled={blocked||work.attached}
              onChange={e => {C(e.target.checked); setTarget(null);}}/>정정·맥락 재구성</label>
          </div>}
          <label className="personal-switch">
            <span><b>{hosted?"기억과 이전 대화 활용":"기억 활용"}</b>
              <small>{common?"모델이나 기기가 바뀌어도 관련 대화와 저장한 기억을 참고합니다.":hosted?(info(storage)?.name+"에서 새 대화를 시작해도 저장한 선호와 관련 대화를 참고합니다."):"답변할 때 저장한 기억을 참고합니다."}</small>
            </span>
            <input type="checkbox" role="switch" aria-label="기억 활용" checked={!!me.personalize} disabled={blocked}
              onChange={e => navigate(async () => {
                const enabled = e.target.checked;
                await req("/personalize","PUT",{enabled});
                if (directChat && !hosted) H(enabled);
                await refresh();
              })}/>
          </label>
          {common && <label className="personal-switch">
            <span><b>자동 기억</b>
              <small>직접 알려 준 선호와 결정을 기억하고, 매일 새벽 3시(한국 시간)에 새 대화에서 반복된 요청을 정리합니다. ‘이번만’은 제외합니다.</small>
              <small>{me.personalize && me.autoMemory
                ? (info(daily?.model||model)?.name||daily?.model)+"로 정리할 때 모델 사용료가 발생할 수 있습니다."
                : "끄면 새 기억 저장과 매일 정리를 멈춥니다. 저장한 기억은 남습니다."}</small>
              {daily && <small className="memory-status" role="status">{dailyStatus(daily)}</small>}
            </span>
            <input type="checkbox" role="switch" aria-label="자동 기억" checked={!!me.personalize && !!me.autoMemory}
              disabled={blocked || !me.personalize} onChange={e=>{
                const enabled=e.currentTarget.checked;
                void navigate(async()=>{
                  await req("/account/auto-memory","PUT",{enabled},me.commonModels?.includes(model)?model:storage);
                  await refresh();
                });
              }}/>
          </label>}
          {threadOnly&&<p>지금 선택한 모델에는 이 자료함의 기억이 전달되지 않습니다.</p>}
          {!me.personalize&&<p>꺼 두어도 저장된 기억은 남습니다.</p>}
          <div className="memory-heading"><h3>저장한 기억</h3>
            {!editingMemory&&<button className="secondary" disabled={blocked} onClick={()=>{MB("");setEditingMemory("new");}}>
              <Icon name="plus" size={15}/>선호 추가</button>}
          </div>
          {editingMemory?<form className="preference-form" onSubmit={e=>{
            e.preventDefault();
            const prior=editingMemory==="new"?null:editingMemory;
            if(blocked||!memoryBody.trim())return;
            void navigate(async()=>{
              await req("/memories/"+(prior?.id??"new"),"PUT",{
                body:memoryBody.trim(),kind:prior?.kind??"preference",scope:prior?.scope??"global",
                active:prior?.confirmed?!!prior.active:true,confirmed:true,
              });
              resetMemory();
              await refresh();
            });
          }}>
            <label>{editingMemory==="new"?"선호하는 답변 방식":"기억 내용"}
              <textarea id="memory-body" autoFocus placeholder="예) 결론을 먼저 쓰고 수치는 표로 보여 줘." rows={3}
                value={memoryBody} onChange={e=>MB(e.target.value)}/>
            </label>
            <small>{editingMemory==="new"?"이 자료함의 모든 업무에 적용할 선호만 적어 주세요.":
              "적용 범위 · "+memoryScope(editingMemory)}</small>
            <div className="organize-actions"><button className="secondary" type="button" onClick={resetMemory}>취소</button>
              <button className="primary" disabled={blocked||!memoryBody.trim()}>저장</button></div>
          </form>:<p>답변 방식은 대화 중에도 “기억해 줘”라고 알려 줄 수 있습니다. 기억을 삭제해도 원래 대화는 남습니다.</p>}
          {mem.filter((m):m is Memory=>m.kind!=="decision").map(m=><div key={m.id} className="data-row">
            <small className="memory-origin">{memoryScope(m)}
              {m.dailyModel?" · 매일 기억 정리 · "+(info(m.dailyModel)?.name||m.dailyModel):!!m.basis?.length && " · 반복 요청으로 자동 저장"}
              {m.updated ? " · "+new Date(m.updated*1000).toLocaleDateString("ko-KR"):""}
              {!m.confirmed?" · 확인 대기":!m.active?" · 사용 중지":""}</small>
            <p>{m.body}</p>
            <div className="data-actions">
              {m.source?.startsWith("T") && me.workspaces && <button disabled={blocked}
                onClick={()=>returnToSource(m.source)}>근거 대화</button>}
              {m.basis?.map((tid,i)=><button key={tid} disabled={blocked}
                onClick={()=>returnToSource(tid)}>반복 근거 {i+1}</button>)}
              <button disabled={blocked||!!editingMemory} onClick={()=>{MB(m.body);setEditingMemory(m);
                requestAnimationFrame(()=>document.getElementById("memory-body")?.focus());}}>{m.confirmed?"수정":"검토"}</button>
              {!!m.confirmed && <button disabled={blocked||!!editingMemory} onClick={()=>navigate(async()=>{
                await req("/memories/"+m.id,"PUT",{body:m.body,kind:m.kind,scope:m.scope,active:!m.active,confirmed:true});
                await refresh();
              })}>{m.active?"사용 중지":"다시 사용"}</button>}
              <button className="danger" disabled={blocked||!!editingMemory} onClick={()=>{
                if(confirm("이 기억을 삭제할까요? 원래 대화는 유지됩니다."))void navigate(async()=>{
                  await req("/memories/"+m.id,"DELETE");
                  await refresh();
                });
              }}>삭제</button>
            </div>
          </div>)}
          {me.workspaces&&<Decisions chat={chat} items={mem.filter((m):m is Decision=>m.kind==="decision")}
            docs={docs} home={common ? undefined : storage} origin={returnToSource} save={saveLink} enabled={!!me.personalize} disabled={blocked}/>}
        </section>}
      </div>
    </Modal>}
    {evidence && <Modal title="출처 원문" closeLabel="원문 닫기" close={() => EV("")} variant="evidence">
      <div className="panel-body">
        {origin?.startsWith("T") && !example && me?.workspaces && <button className="secondary" disabled={blocked}
          onClick={()=>returnToSource(origin)}>원래 대화로 이동</button>}
        {origin?.startsWith("D") && filesById.has(origin) && <button className="secondary"
          onClick={()=>void act(()=>fileDownload(filesById.get(origin)!))}>이 판본 원본 다운로드</button>}
        <pre>{evidence}</pre>
      </div>
    </Modal>}
  </div>;
}
createRoot(document.getElementById("root")!).render(<App/>);
