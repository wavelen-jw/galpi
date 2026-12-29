import {pressDraft, pressLayoutRequested} from "./pressRelease";
import {localTime} from "./versionLabel";
import {editorFeatures,editorSandbox} from "./editorFrame";
import {canPrepareEditor} from "./editorResources";
import {liveInAnotherTab} from "./liveTab";
import {traceId} from "./operations";
import {EditorHistory} from "./Versions";
import type {Binding} from "onedit-ai-host-sdk";
import {MemoPicker,BatchDialog} from "./MemoPicker";
import {MemoBatch,supportsMemos,type MemoChoice} from "./onedit";
import {EditorStatus} from "./EditorStatus";
import {ConflictCopy} from "./ConflictCopy";
import {savedHead,StaleRecovery,useNewEdition} from "./DraftRecovery";
import {restriction} from "./selectionStatus";
import {useSelectionLink} from "./useSelectionLink";
import {flushSync} from "react-dom";
import {GuestLink} from "./Coauthor";
import {bindShare,type TeamLink as SharingTarget} from "./Teams";
type ShareAction={share?:(link:SharingTarget)=>void};
import {friendly} from "./editorErrors";
import {quotedChange} from "./composeHints";
import {workspaceTitle,WorkspaceOptions, type Space} from "./workspace";
import {notifyLibraryChanged,useLibraryPages} from "./libraryPages";
import {useEditorFocus,useHostSave} from "./useHostSave";
import { Review } from "./DocumentPanels";
export { DocumentActions } from "./DocumentPanels";
import { useEffect, useMemo, useReducer, useRef, useState } from "react";
import type { Chat, Doc, Turn } from "./chatTypes";
import { Editor, same, findPageSize, explain, hostApi, type HostAccess, type Choice, type Link, type DeskItem, type Pin, type ModelSelection, type WorkingEdit } from "./onedit";
import {weeklyBundle} from "./WeeklyCompilation";
import { Icon, Modal, useAction } from "./ui";
import { parseScope } from "./forms";
import { REPORT_STYLE } from "./publicReport";
import { SkillLibrary, type WritingChoice, type WritingFiles } from "./WritingSkills";
import type { TemplateFile } from "./onedit";
import {EditorHandoff} from "./WeeklyHandoff";
import {SharedEditor,TeamPanel} from "./TeamPanel";
import type {PanelTarget,ReviewDrafts} from "./Teams";

declare const __ONEDIT_REPORT__: boolean;

type Intent = "compose" | "report" | "file" | "form" | "working" | WritingChoice | null;
type Send = { automatic?:boolean; context?: ModelSelection; pin?: Pin; exactReplacement?:string; editor?: Editor; shared?:SharedEditor; writingMode?:"off"|"auto"; layoutPin?:string };
type WarmEditor = {
  frame?:Editor;
  ready:Promise<Editor>;
  begin:()=>void;
  attach:(element:HTMLIFrameElement)=>void;
  cancel:()=>void;
};
type Options = {
  saveSpace:string;
  restoreScope:(scope:string)=>void;
  importLocal:(file:File,space:string)=>Promise<string>;
  read:Parameters<typeof useLibraryPages>[0];
  remember:(files:Doc[])=>void;
  leftTeam:(target:import("./Teams").TeamLink)=>void;
  spaces?:Space[];
  enabled: boolean;
  chatVisible: boolean;
  signingOut: boolean;
  common?: boolean;
  chat: Chat | null;
  auth: HostAccess;
  docs: Doc[];
  writingFiles: WritingFiles;
  suggestMemo: (batch?:boolean) => void;
  suggestShorter: () => void;
  issue: (s: string) => void;
  source: (turn: string, id: number) => void;
  focus: () => void;
  prepare: () => void;
  refresh: () => Promise<void>;
  ensureChat: (standalone?:boolean, resume?:string,space?:string) => Promise<string>;
  download: (b: Blob, name: string) => void;
};
const narrow = () => matchMedia("(max-width:960px)").matches;
export const weeklyProof = (t?:Turn) => t?.receipts?.find(r=>r.writingSkill?.key==="weekly-compilation")?.writingSkill;
export const weeklyParts = (t?:Turn) => weeklyProof(t)?.submissions;
const isFile = (name: string) => /\.hwpx?$/i.test(name);
export function useDocuments(o: Options) {
  const [editor, setEditor] = useState<Editor | null>(null);
  const [candidate,setCandidate]=useState<SharedEditor>();
  const [shared, setShared] = useState<SharedEditor>();
  const [visible, show] = useState(false);
  const [solo, setSolo] = useState(false);
  useEffect(()=>{
    if (!solo) return;
    const screen = matchMedia("(max-width:960px)");
    const restore = () => { if (screen.matches) setSolo(false); };
    restore();
    screen.addEventListener("change",restore);
    return ()=>screen.removeEventListener("change",restore);
  },[solo]);
  const [dialog, choose] = useState<false|"skill"|"weekly"|"open"|"library"|"studio"|"newSkill"|{skill:string}|File>(false);
  const chooser=dialog instanceof File?"open":dialog;
  // Retain only the return address. Re-read the current skill and the
  // private draft after leaving the editor, including any changed grants.
  const [trialOrigin,rememberTrial]=useState<{chat:string;key:string}>();
  const [off, setOff] = useState(false);
  const [starting, start] = useState(false);
  const [, redraw] = useReducer((v: number) => v + 1, 0);
  const [unapplied,markUnapplied]=useState<string>();
  const [dismissed,dismiss] = useState<ReadonlySet<string>>(new Set());
  const [intent, setIntent] = useState<Intent>(null);
  const [range,setRange] = useState("1");
  const instance = useRef("");
  const [links, setLinks] = useState<Link[]>([]);
  const [desk, setDesk] = useState<DeskItem[]>([]);
  const [verifiedChat,verifyChat]=useState<string>();
  const [recent,showRecent]=useState<DeskItem & {chat:string}>();
  const [deskRevision, refreshDesk] = useReducer((n:number)=>n+1,0);
  const detached=useRef("");
  const requestedMode=useRef<Pin["mode"] | undefined>(undefined);
  const [composed, mark] = useState("");
  const waiting = useRef<Choice | "blank" | null>(null);
  const [failedOpen,setFailedOpen]=useState<{editor:Editor;id:string;name:string}>();
  const [standby, setStandby] = useState<Editor|null>(null);
  const warm = useRef<WarmEditor|null>(null);
  const opening=useRef(false);
  const available = o.enabled;
  const e = editor;
  const owner=o.auth.headers["X-Galpi-Workspace"]??o.auth.headers.Authorization;
  useEffect(()=>{
    if(!shared)return;
    const warn=(event:BeforeUnloadEvent)=>{
      if(shared.pending||shared.unknown||shared.busy){event.preventDefault();event.returnValue=true;}
    };
    window.addEventListener("beforeunload",warn);
    return ()=>{window.removeEventListener("beforeunload",warn); void shared.close();};
  },[shared]);
  useEffect(()=>{
    if(shared && (!available || shared.closing || shared.account!==owner)){
      setShared(undefined);
      show(false);
    }
  },[available,owner,shared]);
  useEffect(()=>{
    if(!available||!shared||shared.account!==owner||shared.live?.status!=="revoked"||shared.busy)return;
    let active=true;
    void shared.asViewer().then(next=>{
      if(active&&next&&!shared.closing)setShared(prev=>prev===shared?next:prev);
    });
    return ()=>{active=false;};
  },[shared,shared?.live?.status,shared?.busy,available,owner]);
  // Load the real frame only after the chat has painted. Keep it unbound until
  // the user opens it. No empty thread, file or draft is created at sign-in.
  // When switching directly to live, keep an already downloading, empty
  // standby alive just long enough for the shared engine cache to settle.
  // Never wait for it on the live path, or retain it across account changes.
  const blockWarm=!!shared && (!standby || standby.connected || shared.blankFinished || !canPrepareEditor());
  useEffect(()=>{
    if (!available || e || blockWarm || opening.current || o.signingOut) return;
    let stopped=false,begun=false,connecting=false;
    const startRequest=new AbortController();
    let resolveReady!:(frame:Editor)=>void, rejectReady!:(err:unknown)=>void;
    const ready=new Promise<Editor>((resolve,reject)=>{resolveReady=resolve;rejectReady=reject;});
    // Observe background failures even when the user never opens the editor.
    void ready.catch(()=>{});
    const fail=(err:unknown)=>{
      stopped=true;
      slot.frame?.close();
      rejectReady(err);
      if(warm.current===slot){warm.current=null;setStandby(null);}
    };
    const slot:WarmEditor={
      ready,
      begin:()=>{
        if(stopped||begun)return;
        begun=true;
        void Editor.start(o.auth,"",redraw,startRequest.signal).then(frame=>{
          if(stopped)return frame.close();
          slot.frame=frame;
          setStandby(frame);
        }).catch(fail);
      },
      attach:element=>{
        const frame=slot.frame;
        if(stopped||connecting||!frame)return;
        connecting=true;
        void frame.connect(element).then(()=>resolveReady(frame)).catch(fail);
      },
      cancel:()=>{
        startRequest.abort();
        fail(Error("편집 연결이 취소됐습니다."));
      },
    };
    warm.current=slot;
    return ()=>{
      if(warm.current===slot)slot.cancel();
    };
  },[available,e,blockWarm,o.auth.apiRoot,owner,o.signingOut]);
  useEffect(()=>{
    const slot=warm.current;
    if(!shared || !slot?.frame || slot.frame!==standby)return;
    // Match the verified Core loader's maximum wait for an existing fetch.
    const timer=window.setTimeout(()=>{if(warm.current===slot)slot.cancel();},12000);
    void slot.ready.then(()=>{if(warm.current===slot)redraw();},()=>{});
    return ()=>window.clearTimeout(timer);
  },[shared,standby]);
  // A new tab used only for the library need not download an unused editor.
  // Keep an existing warm frame, and let an explicit open bypass the timer.
  useEffect(()=>{
    const slot=warm.current;
    if (!slot || shared || !o.chatVisible || o.signingOut) return;
    let timer:number|undefined;
    const schedule=()=>{
      window.clearTimeout(timer);
      if (!document.hidden) timer=window.setTimeout(()=>{if(canPrepareEditor())slot.begin();},350);
    };
    schedule();
    document.addEventListener("visibilitychange",schedule);
    return ()=>{
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange",schedule);
    };
  },[available,e,shared,o.auth.apiRoot,owner,o.chatVisible,o.signingOut]);
  const scope=o.writingFiles.workspace;
  // A scope change alone is not an HWPX edit. Never export or switch locations for it.
  useEffect(()=>{
    if (!e || e.closed || e.working || e.review || e.operation || e.chat!==o.chat?.id ||
        o.chat.head || !e.draftLocation || scope===e.draftLocation.scope) return;
    e.changeDraftScope(scope);
  },[scope,e,e?.working,e?.review,e?.operation,o.chat?.id,o.chat?.head]);
  const [templates,listTemplates]=useState<TemplateFile[]>([]);
  const [layoutSource,rememberLayout]=useState<{turn:string;handle:string}>();
  const [templateError,templateIssue]=useState("");
  const [revision,reloadTemplates]=useReducer((n:number)=>n+1,0);
  const needsTemplates=useMemo(()=>!!o.chat?.turns.some(
    t=>t.receipts?.some(r=>r.writingSkill||r.writingSkills?.length)), [o.chat?.turns]);
  const templateFiles=o.writingFiles.originals.map(f=>f.id).join(",");
  useEffect(()=>{
    let live=true;
    listTemplates([]);templateIssue("");
    if (!available || !needsTemplates) return;
    hostApi<TemplateFile[]>(o.auth,"templates",{workspace:scope}).then(items=>{
      if(live)listTemplates(items);
    }).catch(err=>{if(live)templateIssue(explain(err));});
    return ()=>{live=false;};
  },[available,needsTemplates,o.auth.apiRoot,scope,revision,templateFiles,o.chat?.head]);
  useEffect(() => {
    showRecent(undefined);
    setLinks([]);
    setDesk([]);
    verifyChat(undefined);
    const chat = o.chat?.id;
    if (!available) return;
    let cancelled = false;
    if(!chat) {
      if(o.common) void hostApi<(DeskItem & {chat:string})[]>(o.auth,"workspace-drafts",{recent:true})
        .then(rows=>{if(!cancelled)showRecent(rows[0]);}).catch(()=>{});
      return ()=>{cancelled=true;};
    }
    const drafts=o.common ? hostApi<DeskItem[]>(o.auth,"resume-list",{chat})
      .then(rows=>{if(!cancelled)setDesk(rows);})
      .catch(()=>{if(!cancelled)o.issue("이 대화의 마지막 작업 문서를 확인하지 못했습니다.");}) : undefined;
    const saved=hostApi<Link[]>(o.auth, "list", { chat })
      .then((rows) => {
        if (!cancelled) setLinks(rows);
      })
      .catch(() => {
        if (!cancelled) o.issue("대화에 저장한 문서 목록을 불러올 수 없습니다.");
      });
    void Promise.all([drafts,saved]).then(()=>{if(!cancelled)verifyChat(chat);});
    return () => {
      cancelled = true;
    };
  }, [o.chat?.id, available, o.docs, o.common, deskRevision,owner]);
  useEffect(()=>{
    if (!e || !o.common || !o.chat) return;
    const hidden=()=>{
      if (document.visibilityState==="hidden" && e.unsaved && e.canBackUp && !e.working)
        void e.flushDraft().catch(()=>{});
    };
    document.addEventListener("visibilitychange",hidden);
    return ()=>document.removeEventListener("visibilitychange",hidden);
  },[e,o.common,o.chat?.id]);
  useEffect(()=>{
    if (!o.common || !o.chat || e) return;
    const recheck=()=>{ if (document.visibilityState==="visible") refreshDesk(); };
    document.addEventListener("visibilitychange",recheck);
    return ()=>document.removeEventListener("visibilitychange",recheck);
  },[e,o.common,o.chat?.id]);
  useEffect(()=>{
    if (e && !e.connected && !starting && o.common && o.chat) refreshDesk();
  },[e,e?.connected,starting,o.common,o.chat?.id]);
  useEffect(() => {
    if (!e) return;
    const warn = (event: BeforeUnloadEvent) => {
      if ((e.unsaved && !e.unchanged) || e.working || e.operation || e.pendingSave || e.state?.composition) {
        event.preventDefault();
        event.returnValue = true;
      }
    };
    window.addEventListener("beforeunload", warn);
    return () => {
      window.removeEventListener("beforeunload", warn);
      e.close();
    };
  }, [e]);
  async function departure(keepWriting=false) {
    if (shared) {
      if(!await shared.leave()){
        if(shared.leaveBlocked)show(true);
        return false;
      }
      setShared(undefined);
    }
    if (starting || e?.working) {
      o.issue("문서 작업이 끝난 뒤 이동하세요.");
      return false;
    }
    if (e?.operation || e?.pendingSave) {
      if (
        !window.confirm(
          "작업 결과가 확인되지 않았습니다. 닫으면 저장하지 않은 편집 내용을 잃을 수 있습니다. 그래도 닫을까요?",
        )
      )
        return false;
    } else if (e?.unsaved) {
      if(e.canBackUp) {
        const matched=e.unchanged;
        try {
          // Undo may still be waiting for the automatic checkpoint to compare the saved edition.
          await e.run(()=>e.flushDraft());
          if(matched && !e.unchanged){
            o.issue("문서 상태가 바뀌었습니다. 변경 내용을 확인한 뒤 다시 닫으세요.");
            return false;
          }
        }
        catch (err) { o.issue(explain(err)); return false; }
        if(!e.unchanged && !window.confirm("변경 내용을 계정 임시본으로 남기고 닫을까요? 정식 저장은 문서에서 저장을 눌러 주세요.")) return false;
      } else if (!window.confirm("마지막으로 보관한 이후의 변경 내용은 사라집니다. 별도 다운로드 없이 닫을까요?")) return false;
    }
    if (e) refreshDesk();
    e?.close();
    setFailedOpen(undefined);
    requestedMode.current=undefined;
    setEditor(null);
    setSolo(false);
    show(false);
    // Keep the outgoing draft intact until navigation installs the next
    // composer's validated skill. Clearing it here can trigger a tab autosave.
    if(!keepWriting)setOff(false);
    if(!keepWriting || typeof intent!=="object")setIntent(null);
    choose(false);
    return true;
  }
  async function work(action: () => Promise<unknown>) {
    if (!e || e.working) return;
    try {
      await e.run(action);
    } catch (err) {
      if (!e.connected) setIntent(null);
      // The editor owns this error. In mobile view the chat can be hidden
      // for the entire operation. Never copy it into a permanent chat alert.
      if (!visible && !e.saveError) o.issue(explain(err));
    }
  }
  function reveal() {
    o.prepare();
    show(true);
    choose(false);
  }
  useEffect(()=>{
    if(candidate&&(!available||candidate.account!==owner||!e)){
      void candidate.close();
      setCandidate(undefined);
    }
  },[available,owner,candidate,e]);
  const [otherTab,setOtherTab]=useState<{account:string;doc:SharingTarget;number:number}>();
  const openPanel=useAction(async (target:PanelTarget,clickedAt:number=performance.now())=>{
    if(!available||!o.common||starting||opening.current)return;
    if(shared?.target.doc.id===target.doc.id&&!shared.closing && shared.live?.status==="online"){
      setSolo(false);
      return reveal();
    }
    const account=o.auth.headers["X-Galpi-Workspace"];
    if(account&&(target.doc.opened||target.checkTab)&&!target.reviewMemos&&await liveInAnotherTab(account,target.doc.id)){
      setOtherTab({account,number:target.doc.number,doc:{team:target.team,doc:target.doc.id,source:target.doc.head}});
      return;
    }
    if(target.handoff && e?.source && (e.source===target.doc.head||e.state?.binding.documentId===target.doc.id)){
      const next=new SharedEditor(target,o.auth,redraw,clickedAt);
      opening.current=true;
      try{
        await e.run(()=>next.transferView(e,()=>flushSync(()=>setCandidate(next))));
        flushSync(()=>{
          setCandidate(undefined);
          setEditor(null);
          setShared(next);
          setSolo(false);
          setIntent(null);
          setOff(false);
          requestedMode.current=undefined;
          reveal();
        });
      }catch{
        setCandidate(undefined);
        void next.close();
        throw Error("공동편집으로 전환하지 못해 개인 문서를 유지했습니다. 저장 상태와 연결을 확인해 주세요.");
      }finally{opening.current=false;}
      return;
    }
    if(!await departure())return;
    setSolo(false);
    setShared(new SharedEditor(target,o.auth,redraw,clickedAt));
    reveal();
  });
  const drafts=useMemo<ReviewDrafts>(()=>new Map(),[o.auth.headers]);
  const teamClient=useMemo(()=>({...o.auth,drafts,openPanel:available?openPanel:undefined}),[o.auth,drafts,openPanel,available]);
  const returning=useRef<{editor:Editor; mount:(frame:HTMLIFrameElement)=>void;
    decide?:(location?:import("./onedit").DraftLocation)=>void}|undefined>(undefined);
  useEffect(()=>()=>{returning.current?.decide?.();returning.current?.editor.close();},[owner,shared,available]);
  async function switchToPersonal(live:SharedEditor|undefined,choice:Choice,backup?:DeskItem){
    opening.current=true;
    start(true);
    let fresh:Editor|undefined;
    let locked=false;
    try{
      const current=live?undefined:e;
      const binding=live?await live.lockForReturn():(await current!.sync()).binding;
      locked=!!live;
      if((backup ? current?.privateRecovery!==backup : current?.unsaved)||current?.state?.composition)throw Error("UNSAVED_CHANGES");
      const chat=backup?current!.chat:o.chat?.id || await o.ensureChat();
      const personal=fresh=await Editor.start(o.auth,chat,redraw);
      if(live?.closing||current?.closed)throw Error();
      await new Promise<void>((resolve,reject)=>{
        returning.current={editor:personal,mount:frame=>{void personal.connect(frame).then(resolve,reject);}};
        setStandby(personal);
      });
      await personal.run(()=>personal.prepare(choice));
      if(backup){
        // Keep the original editor alive until the server and the second
        // frame have both accepted the exact, explicitly reviewed backup.
        const stage=returning.current;
        if(!stage || stage.editor!==personal || personal.review?.kind!=="open" ||
           personal.review.plan.recovered?.version!==backup.version)throw Error("editor_draft_conflict");
        const location=await new Promise<import("./onedit").DraftLocation|undefined>(resolve=>{
          stage.decide=resolve;
          redraw();
        });
        stage.decide=undefined;
        if(!location){
          returning.current=undefined;
          personal.close();
          setStandby(null);
          return;
        }
        if(!current || current.closed || current.privateRecovery!==backup)throw Error("UNSAVED_CHANGES");
        await personal.run(()=>personal.approve(location));
      }
      if(current){
        const state=await current.sync();
        if(current.closed||(backup?current.privateRecovery!==backup:current.unsaved)||state.composition||
            !same(binding,state.binding)||personal.source!==choice.id)
          throw Error("UNSAVED_CHANGES");
        personal.draftLocation??={place:o.docs.find(f=>f.id===choice.id)?.workspace??o.saveSpace,scope};
      }else if(live&&choice.id===live.savedSource)await live.transferView(personal,()=>{},binding);
      else if(live){
        // Keep the room mounted until checked open succeeds. No view handoff between unrelated files.
        if(personal.source!==choice.id)throw Error();
        await live.verifyReturn(binding);
      }
      returning.current=undefined;
      flushSync(()=>{
        setShared(undefined);
        setStandby(null);
        setEditor(personal);
        setSolo(false);
        setIntent(null);
        reveal();
      });
      if(backup&&personal.draftLocation)restoreScope(personal,personal.draftLocation.scope);
    }catch(err){
      returning.current=undefined;
      fresh?.close();
      setStandby(null);
      if(live&&locked){live.checkingExit=false;live.refresh();}
      const message=live?"문서를 열지 못해 공동편집을 유지했습니다. 동기화와 파일을 확인해 주세요.":explain(err);
      if(e){e.invalid=message;redraw();}
      else o.issue(message);
    }finally{opening.current=false;start(false);}
  }
  const pluginDocument=useAction(async(action:"create"|"edit",title:string,markdown:string,run:string)=>{
    if(!available||!o.common||shared||candidate||starting||opening.current||e?.working||e?.pendingSave||
       e?.operation||e?.review||!run||!markdown.trim())
      throw Error("온편집의 개인 문서와 진행 중인 작업을 확인하세요.");
    if(action==="edit"){
      if(!e?.connected||e.closed||!e.name||e.chat!==o.chat?.id)
        throw Error("먼저 온편집에서 개인 문서를 열고 바꿀 부분을 선택하세요.");
      setSolo(false);
      reveal();
      try { await e.run(()=>e.proposePlugin(run,markdown)); }
      catch(err){ throw Error(explain(err),{cause:err}); }
      return;
    }
    if(action!=="create"||e)throw Error("현재 문서를 저장하고 닫은 뒤 새 초안을 여세요.");
    // Never close or replace an existing working copy on a plugin's behalf.
    opening.current=true;
    start(true);
    let fresh:Editor|undefined;
    try{
      const chat=o.chat?.id || await o.ensureChat();
      const slot=warm.current;
      if(slot){
        slot.begin();
        fresh=await slot.ready;
        warm.current=null;
        await fresh.bindChat(chat);
      }else{
        const frame=fresh=await Editor.start(o.auth,chat,redraw);
        await new Promise<void>((resolve,reject)=>{
          returning.current={editor:frame,mount:element=>{void frame.connect(element).then(resolve,reject);}};
          setStandby(frame);
        });
      }
      const personal=fresh;
      personal.draftLocation={place:o.saveSpace,scope};
      await personal.run(()=>personal.prepare({id:"",answer:markdown,fileTitle:title},undefined,run));
      if(personal.closed||personal.review?.kind!=="create")throw Error("PREVIEW_EXPIRED");
      setEditor(personal);
      setSolo(false);
      setIntent(null);
      reveal();
    }catch(err){
      fresh?.close();
      throw Error(explain(err),{cause:err});
    }finally{
      returning.current=undefined;
      setStandby(null);
      opening.current=false;
      start(false);
    }
  });
  const openPicked=useAction(async(file:{id:string;name:string},origin:SharedEditor|Editor|null)=>{
    if((shared??e)!==origin||(chooser!=="open"&&chooser!=="library"))return;
    if(!available||starting||opening.current||e?.working||e?.pendingSave||e?.operation||e?.review)return;
    const choice={id:file.id,name:file.name,openDirect:true};
    choose(false);
    if(e?.source===choice.id)return reveal();
    if(shared||e)return switchToPersonal(shared,choice);
    return open(choice);
  });
  async function openWorkspace(choice: Choice | "blank", resumeChat?:string,space?:string) {
    if (starting || opening.current || e?.working) return;
    if (choice!=="blank" && !("answer" in choice) && !choice.resume && e?.connected && e.source===choice.id) {
      setSolo(false);
      return reveal();
    }
    if(o.common && !shared && choice!=="blank" && !("answer" in choice) && choice.openDirect &&
       !choice.resume && !choice.template && /\.hwpx$/i.test(choice.name)){
      opening.current=true;
      const trace=traceId();
      try{
        const access={...o.auth,headers:{...o.auth.headers,"X-Galpi-Trace":trace}};
        const [draft]=await hostApi<(DeskItem & {chat:string;workspace?:string})[]>(access,"workspace-drafts",{source:choice.id});
        if(draft){
          choice={...choice,resume:draft};
          resumeChat=draft.chat;
          space=undefined; // Applying the real search scope waits for explicit restore.
        }else if(space===undefined){
          const id=choice.id;
          space=o.docs.find(f=>f.id===id)?.workspace??undefined;
        }
      }catch(error){
        const reason=(error as Error).message==="login_required" ? friendly.login_required :
          "임시본을 확인하지 못했습니다. 문서를 다시 열어 주세요.";
        o.issue(reason+" 작업번호 "+trace);
        return;
      }finally{opening.current=false;}
    }
    if(shared?.target.handoff && choice!=="blank" && !("answer" in choice) && choice.openDirect &&
       !choice.resume&&!choice.template&&choice.id===shared.savedSource)return switchToPersonal(shared,choice);
    if ((e||shared) && !await departure()) return;
    o.issue("");
    return startEditor(choice,true,resumeChat,space);
  }
  async function reopenSaved(file:{id:string;name:string}) {
    if (!e || e.source!==file.id || e.review || e.operation || e.pendingSave || e.working) return;
    try {
      await e.sync();
      if (e.source!==file.id || !await departure()) return;
      await startEditor({...file,openDirect:true},false);
      setSolo(solo);
    } catch(err) { o.issue(explain(err)); }
  }
  async function open(choice: Choice | "blank") {
    if (starting || opening.current || e?.working) return;
    if(o.common && !e && !shared && choice!=="blank" && !("answer" in choice) &&
       choice.openDirect && !choice.change && !choice.template && !choice.resume && o.chat){
      // A saved card must offer the same reviewed recovery as the workspace.
      return openWorkspace(choice,o.chat.id);
    }
    if (shared) {
      if(choice==="blank")return reveal();
      if(!await departure())return;
    }
    o.issue("");
    if (e?.operation) {
      reveal();
      return;
    }
    if (e && !e.connected) {
      if (choice==="blank" || !("resume" in choice) || !choice.resume?.version || e.pendingSave) {
        reveal();
        o.issue("편집 연결이 끝났습니다. 대화에 남은 임시본 또는 저장본을 확인하세요.");
        return;
      }
      if (!window.confirm("마지막 자동 저장본을 다시 열까요? 자동 저장 이후의 변경은 복구되지 않을 수 있습니다.")) return;
      e.close();
      setEditor(null);
    }
    if (e?.connected && e.untouched && choice!=="blank" && !e.pendingSave && !e.review) {
      try {
        await e.sync();
        if (!e.untouched) throw Error("UNSAVED_CHANGES");
        e.close();
        setEditor(null);
      } catch (err) { o.issue(explain(err)); return; }
    } else if (e?.connected) {
      reveal();
      if (choice==="blank") return;
      if ("resume" in choice && choice.resume?.version && e.name) {
        o.issue("현재 문서를 닫은 후 임시본을 여세요.");
        return;
      }
      if ("change" in choice && choice.change && choice.id===e.source) {
        await work(()=>e.findChange(choice.change!));
        return;
      }
      if (
        ("answer" in choice && choice.id === e.sourceTurn) ||
        (!("answer" in choice) && !choice.template && choice.id === e.source)
      )
        return;
      await work(() => e.prepare(choice));
      return;
    }
    return startEditor(choice,false);
  }
  const openingAt=useRef(0);
  async function startEditor(choice:Choice|"blank",standalone:boolean,resumeChat?:string,space?:string) {
    // An editor can finish opening after the chat has restored its own
    // draft. Keep that skill, never a previous document's layout binding.
    function resetDocumentIntent() {
      setIntent(current=>current && typeof current==="object" && !current.layoutPin ? current : null);
    }
    setFailedOpen(undefined);
    openingAt.current=performance.now();
    setSolo(false);
    opening.current=true;
    start(true);
    try {
      const id = standalone && o.common ? await o.ensureChat(true,resumeChat,space) : o.chat?.id || await o.ensureChat();
      const location=standalone ? {place:space??"",scope:space??""} : {place:o.saveSpace,scope};
      const cached=warm.current;
      if (cached) {
        try {
          // If the click arrives before the handshake, reuse the same work in
          // progress instead of requesting a second editor session and frame.
          cached.begin();
          const frame=await cached.ready;
          if (frame.connected && !frame.closed) {
            await frame.bindChat(id);
            frame.draftLocation=location;
            warm.current=null;
            setEditor(frame);
            setStandby(null);
            resetDocumentIntent();
            reveal();
            await initialize(frame,choice);
            return;
          }
        } catch (err) {
          // Do not retry an admission denial or repeat the asset retry.
          if(err instanceof Error && ["editor_admission_denied","editor_asset_unavailable"].includes(err.message))throw err;
          // Otherwise fall back to a fresh authenticated session.
        }
        cached.cancel();
      }
      const fresh = await Editor.start(o.auth, id, redraw);
      fresh.draftLocation=location;
      waiting.current = choice;
      resetDocumentIntent();
      reveal();
      setEditor(fresh);
    } catch (err) {
      opening.current=false;
      start(false);
      o.issue(explain(err));
    }
  }
  async function initialize(current:Editor, choice:Choice|"blank") {
    try {
      if (!current.closed) {
        await current.run(()=>choice==="blank" ? current.useBlank() : current.prepare(choice));
        if(openingAt.current && current.connected) {
          current.opened(performance.now()-openingAt.current);
          performance.measure("문서 · 열기 완료",{start:openingAt.current});
        }
      }
    } catch (err) {
      if (choice==="blank") {
        current.close();
        setEditor(null);
        show(false);
        o.issue(explain(err));
      } else {
        const code=(err as {code?:string})?.code || (err as Error).message;
        if(!("answer" in choice) && choice.openDirect && !choice.change && !choice.resume &&
           !choice.template && current.canRestartOpen &&
           (err instanceof TypeError || ["PERMISSION_DENIED","TIMEOUT","editor_session"].includes(code))){
          // A failed first open has no document to restore. Keep only the
          // requested version, never an approval, grant or downloaded bytes.
          current.invalid=err instanceof TypeError ? "문서 전송이 중단되어 열지 못했습니다." :
            "문서를 열지 못했습니다. 다시 연결해 로그인과 문서 권한을 확인하세요.";
          setFailedOpen({editor:current,id:choice.id,name:choice.name});
        }else if(narrow()&&!current.staleDraft)o.issue(explain(err));
      }
    } finally { opening.current=false;start(false); }
  }
  const retryOpen=failedOpen && e && e===failedOpen.editor && e.chat===o.chat?.id &&
    e.canRestartOpen && !shared ? async()=>{
      if(opening.current || starting || !e.canRestartOpen)return;
      e.close();
      setEditor(null);
      o.issue("");
      await startEditor({id:failedOpen.id,name:failedOpen.name,openDirect:true},false);
    }:undefined;
  function attach(frame: HTMLIFrameElement, mounted:Editor) {
    if(returning.current?.editor===mounted)return returning.current.mount(frame);
    if (!e) {
      const slot=warm.current;
      if (slot && slot.frame===standby)slot.attach(frame);
      return;
    }
    if (e.closed || !waiting.current) return;
    const choice = waiting.current;
    waiting.current = null;
    e.connect(frame).then(()=>initialize(e,choice)).catch((err) => {
      opening.current=false;
      start(false);
      if (!e.closed) {
        o.issue(explain(err));
        e.close();
        setEditor(null);
        show(false);
      }
    });
  }
  const restoreScope=useAction((current:Editor,scope:string)=>{
    if(e===current && !e.closed && o.chat?.id===e.chat && !o.chat.head)o.restoreScope(scope);
  });
  async function cancelRestore(){
    if(!e||e.working||starting)return;
    if(e.name)return work(()=>e.cancel());
    if(await departure())choose("library");
  }
  async function openNewest(file:Pick<Doc,"id">){
    if(!e || e.working || e.closed || starting || opening.current || e.review || e.operation || e.pendingSave || e.unsaved)return;
    const source=e.staleDraft?.source??e.source;
    if(!source)return;
    try {
      const newest=await savedHead(o.read,source);
      if(!newest||newest.id!==file.id)throw Error("저장본이 다시 변경됐습니다. 업무공간에서 최신 버전을 확인하세요.");
      if(e.closed||e.working||e.review||e.operation||e.pendingSave||e.unsaved||opening.current||
         (e.staleDraft?.source??e.source)!==source)return;
      o.remember([newest]);
      const choice={id:newest.id,name:newest.name,openDirect:true};
      if(e.name)return switchToPersonal(undefined,choice);
      e.draftLocation={place:newest.workspace??"",scope};
      await work(()=>e.prepare(choice));
    }catch(err){if(!e.closed){e.invalid=explain(err);redraw();}}
  }
  function openRecovery(item:DeskItem){
    if(!e || e.closed || e.working || starting || opening.current || e.pendingSave || e.review || e.operation ||
      !item.source || e.privateRecovery!==item)return;
    return switchToPersonal(undefined,{id:item.source,name:item.name,resume:item},item);
  }
  async function approve(location?:import("./onedit").DraftLocation) {
    if (!e?.review) return;
    const keep = intent==="working" && e.review.kind==="edit";
    await work(async () => {
      const item=e.review;
      await e.approve(location);
      if(item?.kind==="open" && item.plan.recovered && item.location && e.draftLocation===item.location)
        restoreScope(e,item.location.scope);
      if(item?.kind==="edit"&&item.turn&&e.lastEdit?.turn===item.turn){
        const id=item.turn;
        markUnapplied(undefined);
        dismiss(prev=>{const next=new Set(prev);next.delete(id);return next;});
      }
      if (!keep) setIntent(null);
    });
  }
  function compose(style:"compose"|"report"|WritingChoice="compose") {
    if (e?.pin || intent==="working" || intent==="file" || intent==="form") {
      o.issue("먼저 선택한 문서 범위를 확인하고 연결을 해제하세요.");
      choose(false);
      return;
    }
    choose(false);
    setOff(false);
    setIntent(style);
    o.prepare();
    o.focus();
    if (!e || narrow()) show(false);
  }
  function useChat() {
    setSolo(false);
    setIntent(null);
    setOff(false);
    if (narrow()) show(false);
    o.prepare();
    o.issue("");
    o.focus();
  }
  function capture(ordinal?: number,memo?:MemoChoice,mode?:Pin["mode"]) {
    if (!e) return;
    void work(async () => {
      const selection=await (ordinal===undefined?e.capture(undefined,memo,mode??requestedMode.current):e.captureEntry(ordinal));
      if(memo)o.suggestMemo(!!memo.batch);
      if(ordinal!==undefined&&requestedMode.current) selection.mode=requestedMode.current;
      requestedMode.current=undefined;
      detached.current=selection.snapshot.binding.documentInstanceId;
      useChat();
    });
  }
  function linkFile() {
    if (!e) return;
    void work(async () => {
      await e.currentFile();
      await e.release();
      useChat();
      setIntent("file");
    });
  }
  function linkScope(mode: "working" | "form") {
    if (!e || !(mode==="working" ? e.canLink : e.canFillForm)) return;
    void work(async () => {
      await e.release();
      instance.current=(await e.sync()).binding.documentInstanceId;
      setRange("1");
      useChat();
      setIntent(mode);
    });
  }
  const [transfer,setTransfer]=useState<{source:string;text:string}>();
  useEffect(()=>{if(transfer&&(!available||!e||shared||e.source!==transfer.source))setTransfer(undefined);},[available,e,e?.source,shared,transfer,owner]);
  const [conflict,setConflict]=useState<string>();
  async function save(fileName?: string, keepHistory=false,place?:{workspace:string;shared:boolean}) {
    if (!e) return false;
    let saved=false;
    await work(async () => {
      try {
        const original=e.state?.binding.documentInstanceId;
        const result=await e.save(fileName,keepHistory,place);
        const reopened=e.state?.binding.documentInstanceId;
        if(original && reopened && original!==reopened && e.source===result.hostVersion && !e.copyNeedsOpen){
          // Re-evaluate the new file's permission. Never carry over the old
          // instance, selected range or an explicit opt-out as an opt-in.
          if(detached.current===original)detached.current=reopened;
          if(intent==="working" || intent==="file" || intent==="form")setIntent(null);
        }
        if(o.common && result) {
          void o.read("/account/library/lookup","POST",{ids:[result.hostVersion]})
            .then(rows=>o.remember(rows as Doc[])).catch(()=>{});
          refreshDesk();
        }
        notifyLibraryChanged();
        setConflict(undefined);
        saved=true;
      } catch(error){
        if(error instanceof Error && /^editor_(private_recovery|live_conflict|save_conflict|draft_conflict)$/.test(error.message))
          setConflict(e.session.sessionId);
        refreshDesk();throw error;
      } finally {
        await o.refresh();
      }
    });
    return saved;
  }
  const linkedTurn = e?.sourceTurn ?? (e?.source ? links.find(l=>l.id===e.source)?.turn : null);
  const weeklyTurn = o.chat?.turns.find(t=>t.id===linkedTurn && weeklyParts(t));
  const shrinkPages = !weeklyTurn && e?.createdPages && e.createdPages>1 && !e.edited && !e.source &&
    e.sourceTurn===o.chat?.head && o.chat?.turns.some(t=>/(?:한|(?<!\d)1)\s*(?:쪽|페이지)/.test(t.question))
    ? e.createdPages : undefined;
  async function withSummary() {
    const turn = weeklyTurn;
    const parts=weeklyParts(turn);
    if (!e || !turn || !parts) return;
    await work(async()=>{
      const state=await e.sync();
      let source:Pick<Doc,"id"|"version">|undefined=o.docs.find(d=>d.id===e.source);
      if (state.dirty || !source || e.pendingSave) {
        try {
          const saved=await e.save();
          notifyLibraryChanged();
          source={id:saved.hostVersion, version:saved.version};
        } finally { await o.refresh(); }
      }
      const {id,version}=source;
      const current=async()=>{
        const live=await e.sync();
        if (live.dirty || live.binding.documentInstanceId!==state.binding.documentInstanceId ||
            live.binding.hostVersion!==id || e.source!==id || (e.sourceTurn && e.sourceTurn!==turn.id))
          throw Error("STALE_DOCUMENT");
      };
      await current();
      const {file,report}=await weeklyBundle(o.auth,turn.workspace||"",parts.map(p=>({...p,name:o.docs.find(d=>d.id===p.id)?.name})),{id,version,turn:turn.id});
      await current();
      o.download(file,file.name);
      e.message="전체 요약 1쪽과 제출본 "+parts.length+"개를 묶어 총 "+report.pages+"쪽의 다운로드를 시작했습니다.";
    });
  }
  async function download() {
    if (!e) return;
    await work(async () => {
      const x = await e.export("download");
      let delivered=false;
      try {
        const filename=e.source && e.unsaved ? e.name.replace(/(?:\.hwpx?)?$/i," (수정본).hwpx") : e.name;
        o.download(new Blob([x.bytes], { type: "application/hwp+zip" }), filename);
        delivered=true;
        e.message = !e.unsaved && e.source && !e.state?.source?.conversionRequired
          ? "업무공간에 저장된 HWPX 다운로드를 시작했습니다."
          : "HWPX 다운로드를 시작했습니다. 업무공간에 저장하려면 저장을 누르세요.";
      } finally {
        await e.releaseExport(x,delivered);
      }
    });
  }
  const [memoTarget,setMemoTarget]=useState<{editor:Editor;binding:Binding;revision:number}>();
  function beginMemo(){
    if(e?.canCreateMemo && e.state?.hasSelection)
      setMemoTarget({editor:e,binding:e.state.binding,revision:e.state.selectionRevision});
    else o.issue("메모를 남길 글을 다시 선택하세요.");
  }
  function unpin() {
    dismissSelection();
    if(shared?.pin)void shared.clear();
    requestedMode.current=undefined;
    detached.current=e?.state?.binding.documentInstanceId ?? "";
    if (e?.pin || e?.staleMode) void work(() => e.release());
    setIntent(null);
  }
  const current = e?.source ? o.docs.find((d) => d.id === e.source) : null;
  const pin = e?.pin;
  const openId=e?.state?.binding.documentInstanceId;
  // A visible, removable link; only the working window is read at send time.
  useEffect(()=>{
    if(!e || !e.connected || !openId || !o.common || !e.canLink || !e.name || e.working || e.review || pin || intent ||
       detached.current===openId || !(e.edited || e.needsSave || (e.sourceTurn && !e.source) || (e.source && current?.approved)) ||
       (e.source && !current?.pending && !current?.approved)) return;
    instance.current=openId;
    setRange("1");
    setIntent("working");
  },[e,e?.connected,openId,e?.edited,e?.needsSave,e?.sourceTurn,e?.source,e?.working,e?.review,e?.name,current?.approved,current?.pending,pin,intent,o.common]);
  const stale = !!shared?.invalid || (!intent && !!e?.staleMode);
  const canPreview = available && o.common && o.chatVisible && !chooser && !starting && !stale &&
    !pin && !shared?.pin && (!intent || intent==="working") && !candidate && !standby;
  const selectionGate = !canPreview ? undefined : shared ?
    shared.ready && shared.canEdit && !shared.unknown && !shared.review && !shared.batch && !shared.previousOperation
      ? shared.selection : undefined :
    e?.connected && e.name && !e.review && !e.batch && !e.operation && !e.pendingSave && !e.state?.composition &&
      !e.state?.readonly && !e.templateCopy && (!e.source || current?.approved || current?.pending)
      ? e.selection : undefined;
  const {automatic,dismiss:dismissSelection}=useSelectionLink((shared??e)?.selection,!!selectionGate);
  const automaticPending=!!selectionGate?.pending || !!automatic && !automatic.preview;
  const normalizedRange=range.trim().replace(/\s*,\s*/g,",");
  const invalidRange=!automatic && intent==="working" && !/^[1-9]\d{0,4}(?:,[1-9]\d{0,4})?$/.test(normalizedRange);
  const attached = !!(automatic || shared?.pin || pin || intent || stale);
  const writing = intent && typeof intent === "object" ? intent : null;
  const exactFiles = writing?.weekly;
  const missingFile = !!exactFiles && (writing.files.length!==o.writingFiles.files.length ||
    writing.files.some((id,i)=>id!==o.writingFiles.files[i]?.id)) || !!writing?.files.some(id=>{
    const files = id===writing.fromLibrary ? o.writingFiles.saved : o.writingFiles.files;
    return !files.some(f=>f.id===id);
  });
  const needsGrant = (!!pin || intent === "file" || intent === "form" || intent === "working") &&
    !!e?.source && !current?.approved && !current?.pending;
  const canPick = !automatic && !shared?.pin && !pin && (!intent || !!writing || intent==="compose");
  const pickSkill = () => choose("skill");
  function chooseMode(disabled:boolean) {
    if (!canPick) return;
    if (writing) setIntent(null);
    setOff(disabled);
    if(!e || narrow())show(false);
    choose(false);
    o.focus();
  }
  function accepted(){
    setOff(false);
    if (writing) setIntent(null);
  }
  function restoreWriting(choice:WritingChoice|"off"|undefined){
    setOff(choice==="off");
    setIntent(typeof choice==="object"?choice:null);
  }
  async function beforeSend(id: string, retry?: Turn, question=""): Promise<Send> {
    if (!available) return {};
    if (!retry && automaticPending) throw Error("선택한 글을 확인한 뒤 전송하세요.");
    if (!retry && automatic) {
      if (!automatic.preview || !selectionGate?.matches(automatic.preview)) throw Error("STALE_DOCUMENT");
      const mode=automatic.canEdit ? "edit" : "ask";
      if (shared) {
        await shared.capture(()=>{},undefined,mode);
        const picked=shared.pin;
        if(!picked)throw Error("STALE_DOCUMENT");
        picked.automatic=true;
        try {
          const context=await shared.context();
          if(!automatic.matches(picked))throw Error("STALE_DOCUMENT");
          return {context,shared,pin:picked,automatic:true};
        } catch(error) {
          if(shared.pin===picked)await shared.clear();
          throw error;
        }
      }
      if(!e || e.chat!==id || !e.connected || needsGrant)throw Error("STALE_DOCUMENT");
      return e.run(async()=>{
        const picked=await e.capture(undefined,undefined,mode);
        picked.automatic=true;
        try {
          const context=await e.context(picked);
          if(!automatic.matches(picked))throw Error("STALE_DOCUMENT");
          setIntent(null);
          detached.current=picked.snapshot.binding.documentInstanceId;
          return {context,editor:e,pin:picked,automatic:true};
        } catch(error) {
          if(e.pin===picked)await e.release();
          throw error;
        }
      });
    }
    if (shared?.pin) {
      if(retry)throw Error("STALE_DOCUMENT");
      return {context:await shared.context(),pin:shared.pin,shared};
    }
    if (retry) {
      const r=retry.receipts?.find(x=>x.writingSkill || x.requestedWriting) ??
        retry.receipts?.find(x=>x.writingMode || x.presentation || x.documentMode);
      const w=r?.writingSkill ?? r?.requestedWriting;
      if ((w?.kind==="builtin" || w?.kind==="personal") && w.selection!=="auto" && w.key && w.sha256)
        return {context:{mode:"compose",writing:{key:w.key,sha256:w.sha256}}};
      if (w?.kind==="reference" && w.reference)
        return {context:{mode:"compose",writing:{reference:w.reference}}};
      // Inherited presentation is a preview choice, not a new composition request.
      if (r?.presentation===REPORT_STYLE && r.writingMode!=="auto") return {context:{mode:"compose",style:REPORT_STYLE}};
      if (r?.documentMode==="compose" && (!w || w.selection==="auto"))
        return {context:{mode:"compose"},writingMode:r.writingMode};
      return {writingMode:r?.writingMode};
    }
    const writingMode = off ? "off" : "auto";
    if (stale) throw Error("STALE_DOCUMENT");
    if (!attached) return {writingMode};
    if (writing) {
      if (missingFile) throw Error("editor_writing_selection");
      // This pin stays in this tab. It is not part of the model selection or the upload list.
      return { context: { mode:"compose", writing:writing.spec }, layoutPin:writing.layoutPin };
    }
    if (intent === "report") return { context: { mode:"compose", style:REPORT_STYLE } };
    if (intent === "compose") return { context: { mode: intent }, writingMode };
    if (!e || !e.connected || e.chat !== id || e.operation || needsGrant)
      throw Error(needsGrant ? "editor_file_permission" : "STALE_DOCUMENT");
    const change = !pin && intent==="working" ? quotedChange(question) : undefined;
    if (change) {
      return e.run(async()=>{
        if (e.copyNeedsOpen) throw Error("STALE_DOCUMENT");
        const selected=await e.captureExact(normalizedRange,instance.current,change.before,change.kind);
        try {
          const context=await e.context(selected,true);
          setIntent(null);
          return {context,pin:selected,editor:e,exactReplacement:change.after};
        } catch(err) {
          if (e.pin===selected) await e.release();
          throw err;
        }
      });
    }
    const context = await e.run(async () => {
      if (e.copyNeedsOpen) throw Error("사본의 연결을 확인하지 못했습니다. 변경 내용을 보관하고 업무공간에서 사본을 다시 열어 주세요.");
      if (pin) return e.context(pin);
      if (intent === "working") return e.workingContext(normalizedRange,instance.current);
      if (intent === "form") return e.formContext(parseScope(range),instance.current);
      return e.currentFile();
    });
    return { context, pin, editor: e, writingMode:context.mode==="file" ? writingMode : undefined };
  }
  async function afterSend(s: Send, turn?: Turn, proposal?: WorkingEdit, retry=false) {
    if (!retry && s.context?.mode !== "working") setIntent(null);
    if (s.automatic && s.pin) {
      const edit=turn?.status==="completed" && s.pin.mode==="edit" &&
        turn.receipts?.some(r=>r.documentMode==="edit");
      const gate=(s.shared??s.editor)?.selection;
      if(!edit || !gate?.matches(s.pin.snapshot)){
        if(edit)o.issue("선택한 범위가 바뀌어 수정안을 적용하지 않았습니다. 다시 선택하세요.");
        return;
      }
    }
    if (turn?.status !== "completed" || !s.context) return;
    if(s.pin?.memoBatch){
      const batch=new MemoBatch(turn.id,s.pin.snapshot.binding,s.pin.memoBatch,turn.answer);
      if(s.shared && s.shared===shared && !shared.closing && shared.pin===s.pin){
        shared.batch=batch;await shared.clear();reveal();
      }else if(!s.shared&&e&&s.editor===e&&!e.closed&&e.pin===s.pin){
        e.batch=batch;await e.release();reveal();
      }
      return;
    }
    if (s.shared && s.pin) {
      if(s.shared===shared&&!shared.closing){
        if (s.pin.mode==="ask") {
          if (shared.pin===s.pin) await shared.clear();
          return;
        }
        reveal();
        await shared.propose(s.pin,turn.id,turn.answer);
      }
      return;
    }
    if (s.context.mode === "compose") {
      if (s.layoutPin) rememberLayout({turn:turn.id,handle:s.layoutPin});
      mark(turn.id);
      return;
    }
    if (s.context.mode==="working") {
      markUnapplied(turn.id);
      if (!e || s.editor!==e || e.closed || !e.state || !same(s.context.binding,e.state.binding)){
        o.issue("작업 문서가 바뀌어 반영하지 않았습니다. 최신 문서와 수정 위치를 다시 확인하세요.");
        return;
      }
      if (e && s.editor===e && !e.closed) {
        const doc=s.context;
        const refs=new Set(turn.answer.match(/(?<![a-zA-Z0-9])F[1-9]\d*(?![a-zA-Z0-9])/g));
        // Same order as onedit.working.linked. Retain no original text or target handles.
        let n=0;
        const positions=(["body","cell"] as const).flatMap(kind=>doc[kind].entries.map(({cell},i)=>{
          const ordinal=doc[kind].start+i;
          const label=(kind==="body"?"본문 ":"표 문단 ")+ordinal+(cell?" · "+cell.row+"행 "+cell.column+"열":"");
          return {ref:"F"+(++n),kind,ordinal,label};
        })).filter(p=>refs.has(p.ref));
        e.reference={turn:turn.id,binding:doc.binding,positions};
        if (!proposal && [doc.body,doc.cell].some(lane=>lane.entries.some(row=>row.text===null)))
          e.message="자동으로 읽을 수 없는 문단이 있습니다. 문서에 반영하려면 바꿀 부분만 선택하고 ‘AI로 수정’을 누르세요.";
        redraw();
      }
      if (proposal?.turn===turn.id && e && s.editor===e && !e.closed) {
        const doc=s.context;
        reveal();
        await work(()=>e.proposeWorking(doc,proposal));
        if(e.review?.kind==="edit") e.review.turn=turn.id;
      }
      return;
    }
    if (s.context.mode==="form" && e && s.editor===e && !e.closed) {
      const {binding}=s.context;
      reveal();
      await work(()=>e.previewForm(binding,turn.id));
      if (!e.review && narrow()) show(false);
      return;
    }
    if (!s.pin || s.editor !== e || !e || e.closed) return;
    if (s.pin.mode === "ask") {
      await e.release();
      return;
    }
    if(s.exactReplacement!==undefined && turn.answer!==s.exactReplacement) {
      if(e.pin===s.pin)await e.release();
      o.issue("답변과 요청한 변경 문구가 달라 문서를 변경하지 않았습니다. 원문과 수정안을 확인하세요.");
      return;
    }
    reveal();
    await work(() => e.propose(s.pin!, turn.answer,undefined,turn.id));
  }
  return {
    reopenEdit:async(id:string)=>{
      if(!e||e.working||e.review||e.pin||e.operation||e.pendingSave)return;
      reveal();
      await work(()=>e.reopen(id));
    },
    unapplied, dismissed, dismissEdit:(id:string)=>dismiss(prev=>new Set(prev).add(id)),
    enabled: available,
    editor: e, topic:o.chat?.title, reopenSaved, retryOpen, pluginDocument,
    otherTab:otherTab?.account===owner?otherTab:undefined,
    dismissOther:()=>setOtherTab(undefined),
    readOther:()=>{if(otherTab&&otherTab.account===owner)o.leftTeam(otherTab.doc);setOtherTab(undefined);},
    shared, candidate, teamClient,
    solo: available && visible && solo && !!(e||shared),
    setSolo,
    focusShared:(memo?:boolean,batch?:boolean)=>{if(memo)o.suggestMemo(batch);useChat();},
    frame: e ?? standby, standby,
    visible: available && visible,
    show,
    chooser, dropped:dialog instanceof File?dialog:undefined, trialOrigin, rememberTrial, openPicked, importLocal:o.common?o.importLocal:undefined, read:o.read, remember:o.remember, spaces:o.spaces, pickSkill, canPick, chooseMode, off, accepted,
    shelf:{current:templates,error:templateError,busy:starting || !!e?.working,refresh:reloadTemplates,
      layoutSource,
      open:(file:TemplateFile,turn?:Turn)=>void open({id:file.id,name:file.name,template:file,from:turn})},
    writing, restoreWriting, missingFile, writingFiles:o.writingFiles, auth:o.auth, saveMarkdown:o.download,
    changedHistory:useAction((rows:Doc[],restored?:Doc)=>{
      if(!e?.source||!rows.some(row=>row.id===e.source))return;
      o.remember(rows);
      refreshDesk();
      notifyLibraryChanged();
      if(restored&&!e.working&&!e.unsaved&&!e.pendingSave&&!e.operation&&!e.review&&!opening.current)
        void switchToPersonal(undefined,{id:restored.id,name:restored.name,openDirect:true});
    }),
    choose,
    recent, checking:available && !!o.chat && verifiedChat!==o.chat.id,
    afterCopy:useAction(async (id:string,name:string,text?:string)=>{
      setTransfer(undefined);
      if(e&&!e.closed&&!e.unsaved&&!e.working&&!e.review&&!e.pendingSave&&!opening.current){
        await switchToPersonal(undefined,{id,name,openDirect:true});
        if(text)setTransfer({source:id,text});
      }
    }),
    transfer,setTransfer,conflict, setConflict, links, desk, resume:(item:DeskItem)=>open({id:item.source ?? item.slot,name:item.name,resume:item}),
    docs: useMemo(()=>o.docs.filter(d=>isFile(d.name)), [o.docs]),
    compose,
    open, openWorkspace,
    departure:()=>departure(),
    leaveChat:()=>departure(true),
    leaveTeam:async()=>{
      if(shared && await departure())o.leftTeam({team:shared.target.team,doc:shared.target.doc.id,source:""});
    },
    attach,
    work,
    approve,cancelRestore,openNewest,openRecovery,
    decideRecovery:(frame:Editor,location?:import("./onedit").DraftLocation)=>{
      if(returning.current?.editor===frame)returning.current.decide?.(location);
    },
    toggle: () => {
      setSolo(false);
      if (visible) return show(false);
      if (shared) return reveal();
      if (!e) return void open("blank");
      o.prepare();
      show(true);
      choose(false);
    },
    beforeSend,
    afterSend,
    composed,
    turn:(id:string)=> o.chat?.turns.find(t=>t.id===id),
    capture,
    linkFile,
    linkScope, range, setRange, clearIssue:()=>o.issue(""), source:o.source,
    save,
    download, withSummary, weeklyTurn, shrinkPages,
    shorten:()=>{useChat();o.suggestShorter();},
    repeatMode:(mode:"ask"|"edit"|"working")=>{
      requestedMode.current=mode==="working" ? undefined : mode;
      if(e?.pin && !e.pin.selection && mode!=="working") e.pin={...e.pin,mode};
    },
    unpin,beginMemo,memoTarget,setMemoTarget,
    intent,
    automatic, automaticPending, attached, stale, invalidRange,
    needsGrant,
    current,saveSpace:e?.draftLocation?.place??o.saveSpace, destination:workspaceTitle(o.spaces,current?.workspace),
    blocked: starting || !!shared?.checkingExit || !!e?.working || !!e?.review || !!e?.operation || !!shared?.busy || !!shared?.review,
    starting,
    changeMode: (mode: Pin["mode"]) => {
      if (shared?.pin && !shared.review && !shared.unknown && !shared.busy) {
        void shared.changeMode(mode).then(o.focus);
      } else if (pin && e) {
        const gate=e.selection;
        if(gate&&pin.selection&&mode!==pin.mode){
          void work(async()=>{
            await gate.switchMode(pin,mode,120,()=>e.pin===pin&&e.connected&&!e.closed);
            o.focus();
          });
          return;
        }
        e.pin = { ...pin, mode };
        redraw();
        o.focus();
      }
    },
    hideTargets: () => {
      if (e) {
        e.window = undefined;
        redraw();
      }
    },
  };
}
export type Control = ReturnType<typeof useDocuments>;

// Isolate the small subset of editor state displayed alongside past answers.
// The working copy can mutate without changing the Editor object's identity.
export function useDocumentActions(d: Control) {
  const {auth, unapplied, dismissed, composed, links, desk, checking, show, saveMarkdown} = d;
  const {source, sourceTurn, displayName:editorName} = d.editor?.connected ? d.editor : {};
  const topic=d.topic;
  const {current, layoutSource} = d.shelf;
  const open = useAction(d.open);
  const resume = useAction(d.resume);
  const openTemplate = useAction(d.shelf.open);
  const lastEdit=d.editor?.lastEdit;
  const undoEdit=useAction((turn:string)=>{
    const editor=d.editor;
    if(editor?.lastEdit?.turn!==turn || editor.working || d.blocked)return;
    void d.work(()=>editor.history("undo",turn));
  });
  const reopen=useAction(d.reopenEdit);
  const retry=d.editor?.cancelled?.turn;
  const reviewing=d.editor?.review?.kind==="edit"?d.editor.review.turn:undefined;
  const reference=d.editor?.reference;
  const locate=useAction((turn:string,ref:string)=>{
    const e=d.editor, link=e?.reference;
    const pos=link?.positions.find(p=>p.ref===ref);
    if (!e || !link || link.turn!==turn || !pos || e.review || e.working) return;
    d.show(true);
    void d.work(()=>e.find(pos.kind,pos.ordinal,link.binding));
  });
  return useMemo(() => ({
    lastEdit, undoEdit, unapplied, retry, reviewing, reopen, auth, dismissed, composed, links, desk, checking, show, saveMarkdown, source, sourceTurn,
    current, layoutSource, open, resume, openTemplate, reference, locate, topic, editorName,
  }), [topic, editorName, lastEdit, undoEdit, unapplied, retry, reviewing, reopen, reference, locate, auth, dismissed, composed, links, desk, checking, show, saveMarkdown, source, sourceTurn,
       current, layoutSource, open, resume, openTemplate]);
}

export function SelectionCard({
  d,
  disabled,
  settings,
}: {
  d: Control;
  disabled: boolean;
  settings: () => void;
}) {
  const pin = d.editor?.pin;
  const attached=d.shared?.pin??pin;
  if(d.automatic || attached?.automatic && !d.stale){
    const preview=d.automatic?.preview??attached?.read;
    const failed=d.automatic?.failed;
    const canEdit=d.automatic?.canEdit??(attached?.mode==="edit");
    return <div className="doc-selection auto-selection">
      <div><Icon name="quote" size={15}/>
        <strong>{preview?[...preview.text].length+"자 선택":failed?"선택 확인 실패":"선택 확인 중"}</strong>
        <small>{canEdit?"질문 · 수정 자동 구분":"질문만 가능"}</small>
        {preview && d.editor?.canCreateMemo && !d.shared && <button type="button" className="secondary" disabled={disabled||d.blocked}
          onClick={()=>d.beginMemo()}>메모 추가</button>}
        <button type="button" className="icon-btn" aria-label="선택 영역 해제" disabled={disabled} onClick={d.unpin}><Icon name="cross" size={16}/></button>
      </div>
      {preview?<p>{preview.text}</p>:failed&&<p role="alert">문서에서 글을 다시 선택하거나 선택을 해제하세요.</p>}
    </div>;
  }
  if (!d.attached) return d.editor?.canLink && d.editor.name && !d.shared && !d.editor.state?.readonly ?
    <div className="doc-selection"><div><strong>편집 중 · {d.editor.displayLabel}</strong>
      <button className="secondary" disabled={disabled||d.blocked} onClick={()=>d.linkScope("working")}>현재 문서에 연결</button>
    </div></div> : null;
  const multiple=(d.shared?.pin??pin)?.memoBatch;
  const gate=(d.shared??d.editor)?.selection;
  const checked=!!attached?.selection;
  const matched=checked&&gate?.matches(attached!.snapshot);
  const status=matched?gate?.status:undefined;
  const noEdit=disabled||d.blocked||checked&&!status?.canEdit;
  const noAsk=disabled||d.blocked||checked&&!status?.canAsk;
  const limit=checked&&!matched?"선택을 바꾸려면 문서에서 글을 다시 선택하세요.":restriction(status);
  if(multiple)return <div className="doc-selection">
    <button disabled={disabled} onClick={d.unpin}>선택 해제</button>
    <details><summary>검토 메모 {multiple.length}개 · 반영 전 개별 확인</summary>
      {multiple.map(m=><p key={m.id}>{m.quote} · {m.text}</p>)}</details>
  </div>;
  if (d.shared?.pin)return <div className="doc-selection">
    <div><div className="selection-mode" role="group" aria-label="공동 문서 선택 영역">
        <button disabled={noEdit} aria-pressed={d.shared.pin.mode==="edit"} onClick={()=>d.changeMode("edit")}>
          <Icon name="pen" size={14}/>수정</button>
        <button disabled={noAsk} aria-pressed={d.shared.pin.mode==="ask"} onClick={()=>d.changeMode("ask")}>
          <Icon name="chat" size={14}/>질문</button>
      </div><small>공동 문서 · {d.shared.pin.mode==="ask"?"답변만 받기":"선택 수정"}</small>
      <button className="icon-btn" disabled={disabled} aria-label="선택 영역 해제" onClick={d.unpin}><Icon name="cross" size={16}/></button></div>
    {!d.stale&&limit&&<small role="status">{limit}</small>}
    {!checked&&!d.stale&&d.shared.pin.mode==="edit"&&<small>서식이 섞여 있으면 같은 서식끼리 나눠 선택하세요.</small>}
    {!d.stale&&d.shared.changedSinceSelection&&<small role="status">선택 이후 변경 있음 · 전송 전 선택 원문 재확인</small>}
    {d.shared.pin.memo&&<small>함께 전달할 메모 · {d.shared.pin.memo}</small>}
    <p>{d.stale?"선택이 만료되었거나 문서가 바뀌었습니다. 다시 선택하세요.":d.shared.pin.read.text}</p>
  </div>;
  if (d.stale) return <div className="doc-selection"><div role="alert">
    문서가 변경됐습니다. {d.editor?.staleMode==="ask"?"질문할":"수정할"} 부분을 다시 선택하세요.
    <button disabled={disabled} onClick={d.unpin}>선택 영역 해제</button>
  </div></div>;
  return (
    <div className="doc-selection">
      <div>
        {pin ? <>
          <div className="selection-mode" role="group" aria-label="선택한 글 사용 방법">
            <button disabled={noEdit} aria-pressed={pin.mode==="edit"} onClick={() => d.changeMode("edit")}>
              <Icon name="pen" size={14}/>수정
            </button>
            <button disabled={noAsk} aria-pressed={pin.mode==="ask"} onClick={() => d.changeMode("ask")}>
              <Icon name="chat" size={14}/>질문
            </button>
          </div>
          <small title="앞뒤 문맥은 최대 120자씩 자동으로 참고하며, 수정은 선택한 글에만 적용됩니다.">
            {pin.place && pin.place+" · "}{[...pin.read.text].length.toLocaleString()}자 선택
          </small>
        </> : <>
          <Icon name="file" size={16} />
          <strong>{d.writing ? d.writing.title : d.intent === "report" ? "공공보고서 작성" : d.intent === "working" ? <>편집 중 · {d.current ?
              <>{d.current.name} · <b>v{d.current.version}{d.editor?.unsaved?" 기준":""}</b></> : d.editor?.displayLabel}</> :
            d.intent === "form" ? "서식 채우기 · "+d.editor?.displayLabel : d.intent === "file" ? "현재 저장본 참조" : "한글 문서 작성"}</strong>
        </>}
        <button className="icon-btn" disabled={disabled} aria-label={d.writing?"작성 스킬 해제":pin?"선택 영역 해제":"문서 연결 해제"} onClick={d.unpin}>
          <Icon name="cross" size={16} />
        </button>
      </div>
      {limit&&<small role="status">{limit}</small>}
      {!limit&&pin?.mode==="edit"&&<small>서식이 섞여 있으면 같은 서식끼리 나눠 선택하세요.</small>}
      {pin?.memo&&<small>함께 전달할 메모 · {pin.memo}</small>}
      {d.writing?.weekly && d.missingFile && <button type="button" className="secondary" onClick={()=>d.choose("weekly")}>제출본 다시 확인</button>}
      {d.writing ? <p role={d.missingFile ? "alert" : undefined}>
        {d.missingFile ? (d.writing.weekly?"제출본 목록이 달라졌습니다. 파일 합치기에서 파일과 순서를 다시 확인하세요.":"선택한 첨부가 빠졌습니다. 작성 스킬을 다시 선택하거나 연결을 해제하세요.") : d.writing.hint}
      </p> : d.intent==="working" ? <details className="working-scope">
        <summary>{d.range==="1"?"위치 지정":"시작 문단 "+d.range}</summary>
        <label className="form-range">시작 문단
          <input aria-label="참조 범위" value={d.range} onChange={ev=>{d.setRange(ev.target.value);d.clearIssue();}} disabled={disabled}/>
          {d.invalidRange ? <small role="alert">시작 번호를 1 또는 1,65처럼 입력하세요.</small> : <small>본문,표 순서 · 예시 1,65</small>}
        </label>
        <p>예시 · 표 1의 4행 2열을 수정해 줘. 한 번에 한 문단씩 확인 후 반영합니다.</p>
      </details> : d.intent==="form" ? <>
        <label className="form-range">작성 구역
          <input aria-label="작성 구역" value={d.range} onChange={ev=>d.setRange(ev.target.value)} disabled={disabled}/>
          <small>여러 구역 1,2 · 일부 블록 1:3-8</small>
        </label>
        <p>구역 번호만 쓰면 해당 구역 전체를 모델이 읽습니다. 다른 첨부는 참고자료로만 사용합니다.</p>
      </> : <p>
        {pin?.read.text ??
          (d.intent === "file" ? d.editor?.displayLabel : d.intent === "report" ? "온편집 미리보기에서 항목별 줄 수를 확인할 수 있습니다." : "원하는 내용을 설명하면 문서 초안을 작성합니다.")}
      </p>}
      {d.needsGrant && (
        <button className="grant" onClick={settings}>
          사용이 차단된 파일입니다. 자료 설정 열기
        </button>
      )}
    </div>
  );
}

function OpenDocument({d}:{d:Control}){
  const input=useRef<HTMLInputElement>(null);
  const [library,setLibrary]=useState(d.chooser==="library");
  const [query,setQuery]=useState("");
  const [uploading,setUploading]=useState(false);
  const [error,setError]=useState("");
  const read=useAction((path:string,method:string,body:unknown)=>d.read(path,method,{...body as object,hancom:true}));
  const page=useLibraryPages(read,library&&!!d.importLocal,undefined,query.trim(),false,0);
  const files=d.importLocal?page.docs.filter(f=>isFile(f.name)):d.docs.filter(f=>f.name.includes(query));
  const active=useRef(true);
  useEffect(()=>{active.current=true;return ()=>{active.current=false;};},[]);
  const privateSpaces=d.spaces?.filter(s=>!s.shared)??[];
  const localSpace=privateSpaces.some(s=>s.name===d.saveSpace)?d.saveSpace:"";
  async function local(file:File){
    if(!d.importLocal||uploading)return;
    if(d.editor?.unsaved){setError("현재 문서를 먼저 저장한 후 불러오세요.");return;}
    if(!isFile(file.name)||!file.size){setError("내용이 있는 HWP 또는 HWPX 파일을 선택하세요.");return;}
    setUploading(true);
    setError("");
    try{
      const id=await d.importLocal(file,localSpace);
      if(active.current)await d.openPicked({id,name:file.name},d.shared??d.editor);
    }catch(err){setError(err instanceof Error?err.message:"파일을 열 수 없습니다.");}
    finally{setUploading(false);}
  }
  return <Modal title={library?"업무공간에서 열기":"불러오기"} variant="doc-library" close={()=>{if(!uploading)d.choose(false);}}>
    <div className="panel-body" onDragOver={ev=>{
      if(ev.dataTransfer.types.includes("Files")){ev.preventDefault();ev.dataTransfer.dropEffect=uploading?"none":"copy";}
    }} onDrop={ev=>{
      if(!ev.dataTransfer.types.includes("Files"))return;
      ev.preventDefault();
      if(uploading||!d.importLocal)return;
      const files=ev.dataTransfer.files;
      setLibrary(false);
      if(files.length!==1||!isFile(files[0].name)){setError("HWP 또는 HWPX 파일 한 개를 놓으세요.");return;}
      setError("");d.choose(files[0]);
    }}>
      {!library ? <>
        {d.shared&&<p>선택한 문서를 개인 편집으로 엽니다. 다른 참여자는 계속 공동편집할 수 있습니다.</p>}
        {d.importLocal&&<>
          <input ref={input} hidden type="file" accept=".hwp,.hwpx" onChange={ev=>{
            const file=ev.target.files?.[0];ev.target.value="";if(file)void local(file);
          }}/>
          {d.dropped&&<button className="doc-line" disabled={uploading} onClick={()=>{if(d.dropped)void local(d.dropped);}}>
            <Icon name="file"/><span><b>{d.dropped.name}</b><small>{workspaceTitle(d.spaces,localSpace)}에 올려 열기</small></span>
          </button>}
          <button className="doc-line device-open" disabled={uploading} onClick={()=>input.current?.click()}>
            <Icon name="editor" size={26}/><span><b>{d.dropped?"다른 파일 선택":"이 기기에서"}</b>
              <small>HWP·HWPX 파일을 선택하거나 여기에 놓으세요.</small>
              <small>업로드 위치 · {workspaceTitle(d.spaces,localSpace)}</small></span>
          </button>
        </>}
        <button className="doc-line workspace-open" disabled={uploading} onClick={()=>setLibrary(true)}>
          <Icon name="folder"/><span><b>업무공간에서</b><small>저장한 한글 문서를 찾아 엽니다.</small></span><Icon name="right" size={16}/>
        </button>
        {uploading&&<p role="status">파일을 확인하고 있습니다.</p>}
        {error&&<p role="alert">{error}</p>}
      </> : <>
        <div className="doc-search"><button className="secondary" onClick={()=>setLibrary(false)}>‹ 불러오기</button>
        <input type="search" aria-label="한글 문서 검색" placeholder="한글 문서 검색" maxLength={256}
          value={query} onChange={ev=>setQuery(ev.target.value)}/></div>
        {page.failed?<button className="secondary" onClick={page.reload}>다시 불러오기</button>:
          page.loading?<p role="status">문서를 찾고 있습니다.</p>:
          !files.length&&!page.more&&<p>열 수 있는 한글 문서가 없습니다.</p>}
        {files.map(f=>d.editor?.source===f.id?
          <div className="doc-current" key={f.id}>
            <button className="doc-line" onClick={()=>d.choose(false)}><Icon name="pen"/><span><b>{f.name}</b><small>편집 중 · 돌아가기</small></span></button>
            <button className="secondary" onClick={()=>void d.reopenSaved(f)}>저장본 v{f.version} 다시 열기</button>
          </div>:
          <button className="doc-line" key={f.id} onClick={()=>{d.remember([f]);void d.openPicked(f,d.shared??d.editor);}}>
            <Icon name="file"/><span><b>{f.name}</b><small>{workspaceTitle(d.spaces,f.workspace)} · v{f.version}</small></span>
          </button>)}
        {page.more&&!page.failed&&<button className="secondary" onClick={page.next}>다음 문서 보기</button>}
      </>}
    </div>
  </Modal>;
}
function DocumentChooser({ d }: { d: Control }) {
  const [skills, showSkills] = useState(false);
  if (skills || typeof d.chooser==="object" || d.chooser==="newSkill" || d.chooser==="skill" || d.chooser==="studio" || d.chooser==="weekly") return <SkillLibrary key={typeof d.chooser==="object"?d.chooser.skill:String(d.chooser)} auth={d.auth} pick={d.compose} files={d.writingFiles}
    detailKey={typeof d.chooser==="object"?d.chooser.skill:undefined}
    resumeKey={d.chooser==="newSkill"?"new":d.chooser==="studio"?d.trialOrigin?.key:undefined}
    openTrial={({chat,turn,template},key)=>{
      const press=turn.receipts?.some(r=>r.writingSkill?.style==="press") && pressLayoutRequested(turn.question,"manual") ? pressDraft(turn):undefined;
      d.rememberTrial({chat,key});
      showSkills(false);d.choose(false);
      if(template){void d.openWorkspace({id:template.id,name:template.name,template,from:turn},chat);return;}
      void d.openWorkspace({answer:turn.answer,id:turn.id,refs:turn.refs,press,openDirect:true},chat);
    }}
    weekly={d.chooser==="weekly"} download={d.saveMarkdown} open={(id,name)=>void d.open({id,name})}
    back={skills?()=>showSkills(false):undefined} close={()=>{showSkills(false);d.choose(false);}}
    activeSkill={d.writing&&"key" in d.writing.spec?d.writing.spec.key:undefined} mode={d.writing ? "manual" : d.off ? "off" : "auto"} chooseMode={d.chooseMode}/>;
  const content=(
      <div className="panel-body">
        {d.desk.map((item,i)=><button key={item.slot} className="doc-line resume-edit"
          onClick={()=>void d.resume(item)}>
          <Icon name="pen"/>
          <span><b>{item.version ? "임시본 이어서 편집" : "마지막 문서 열기"}</b>
          <small>{item.originalName?"개인 복구 · "+item.originalName:item.name} · {item.edition?"v"+item.edition+" 기준 · ":""}{localTime(item.touched)}
            {i===0 && item.version ? " · 정식 저장 전" : ""}</small></span>
        </button>)}
        <button className="doc-line new-doc" onClick={()=>d.compose()}>
          <Icon name="compose" />
          <span>
            <b>대화로 문서 작성</b>
            <small>채팅 답변을 한글 문서로 열어 편집합니다.</small>
          </span>
        </button>
        {__ONEDIT_REPORT__ && <button className="doc-line new-report" onClick={()=>d.compose("report")}>
          <Icon name="file" />
          <span><b>공공보고서 작성</b>
            <small>항목당 두 줄, 불가피할 때만 세 줄까지 씁니다.</small>
          </span>
        </button>}
        <button className="doc-line writing-open" disabled={!d.canPick} onClick={()=>showSkills(true)}>
          <Icon name="book" />
          <span><b>작성 스킬</b><small>문서에 맞는 작성법을 고르거나 부서별 주간업무보고를 합칩니다.</small></span>
          <Icon name="arrow" size={16}/>
        </button>
        <button className="doc-line" onClick={()=>d.choose("open")}><Icon name="folder"/>불러오기</button>
      </div>
  );
  return <aside className="onedit-pane editor-launch doc-library" aria-label="온편집">
    <header className="panel-head"><h2><Icon name="editor"/>온편집</h2>
      <button aria-label="편집창 접기" title="편집창 접기" className="icon-btn" onClick={()=>d.show(false)}><Icon name="minimize"/></button>
    </header>
    {content}
  </aside>;
}
function Find({ d, e }: { d: Control; e: Editor }) {
  const w = e.window!;
  const positions=useRef({body:1,cell:1});
  const list=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    positions.current[w.kind]=w.start;
    if (!e.working && list.current) {
      list.current.scrollTop=0;
      list.current.querySelector<HTMLElement>(".doc-tabs button[aria-pressed=true]")?.focus();
    }
  },[w,e.working]);
  const unavailable=w.entries.filter(t=>!t.supported);
  const location=(t:typeof w.entries[number])=>[
    t.cellLocation && "표 "+t.cellLocation.table,
    t.cell && t.cell.row+"행 "+t.cell.column+"열",
    "문단 "+t.ordinal,t.page && t.page+"쪽"
  ].filter(Boolean).join(" · ");
  const find = (kind: "body" | "cell", start = positions.current[kind]) => void d.work(() => e.find(kind, start));
  return (
    <Modal title="수정할 문단 선택" close={d.hideTargets} variant="doc-library">
      <div className="panel-body" ref={list}>
        <p>
          본문과 표의 문단 번호는 각각 셉니다. 일부 글자만 바꾸려면 편집기에서 직접 선택하세요.
        </p>
        <div className="doc-tabs">
          <button aria-pressed={w.kind === "body"} disabled={e.working} onClick={() => find("body")}>
            본문
          </button>
          <button aria-pressed={w.kind === "cell"} disabled={e.working} onClick={() => find("cell")}>
            표 안의 문단
          </button>
        </div>
        {!w.entries.length && <p>조회할 수 있는 문단이 없습니다.</p>}
        {w.entries.filter(t=>t.supported).map((t) => (
          <button
            key={t.ordinal}
            className="doc-line"
            disabled={e.working} onClick={()=>d.capture(t.ordinal)}>
            <span><small>{location(t)}</small>{t.text}</span>
          </button>
        ))}
        {!!unavailable.length && <details key={w.kind+w.start}>
          <summary>선택할 수 없는 항목 {unavailable.length}개 보기</summary>
          <p>빈칸과 지원하지 않는 서식은 편집기에서 직접 입력하세요.</p>
          {unavailable.map(t=><div className="doc-line" key={t.ordinal}>{location(t)}</div>)}
        </details>}
        {e.invalid && (
          <span role="alert" className="doc-warning">
            {e.invalid}
          </span>
        )}
      </div>
      <div className="doc-foot">
        <button
          className="secondary"
          disabled={e.working || w.start <= 1}
          onClick={() => find(w.kind, Math.max(1,w.start - findPageSize))}
        >
          이전
        </button>
        <button className="secondary" disabled={e.working || !w.more} onClick={() => find(w.kind, w.start + w.entries.length)}>
          다음
        </button>
      </div>
    </Modal>
  );
}

function WorkPanel({ d, e, busy,share }: ShareAction & { d: Control; e: Editor; busy: boolean }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [saveName,setSaveName]=useState<string>();
  const [place,pickPlace]=useState("");
  const sharedPlace=!!d.spaces?.find(s=>s.name===place)?.shared;
  const [saveMode,setSaveMode]=useState<"first"|"copy"|"rename">("first");
  const separate=saveMode==="copy";
  const renamed=e.versionBase && saveName!==undefined &&
    saveName.trim().replace(/\.hwpx?$/i,"").trimEnd()+".hwpx"!==e.name;
  useEffect(() => {
    if (frame.current) d.attach(frame.current,e);
  }, [e]);
  const active=d.visible&&!d.shared&&d.editor===e;
  useEditorFocus(frame,e.session.editorOrigin,active&&e.connected&&!!e.name&&!d.starting&&!d.candidate&&!d.standby);
  const locked = d.blocked || busy || !e.connected || !e.name || e.recoveryRequired;
  const state = e.state;
  const selected = state?.hasSelection && !state.composition && !e.operation && !e.pendingSave &&
    (!e.pin || e.pin.snapshot.selectionRevision !== state.selectionRevision);
  const weekly = d.weeklyTurn;
  const saveDisabled = locked || (!e.pendingSave && (e.unchanged ||
    (!e.unsaved && !!e.source && !state?.source?.conversionRequired)));
  const [sharingAfterSave,setSharingAfterSave]=useState(false);
  const [shareCheck,reviewShare]=useState<{binding:NonNullable<Editor["state"]>["binding"];save:boolean}>();
  const proposing=useRef(false);
  async function prepareShare(){
    if(!share||locked||proposing.current||e.pendingSave)return;
    proposing.current=true;
    try{
      await d.work(async()=>{
        const before=await e.sync(), source=e.source;
        if(before.composition)throw Error("COMPOSITION_IN_PROGRESS");
        // Lookup is read-only. /bind would persist a team before consent.
        if(source && e.versionBase){
          const docs=await d.read("/account/library/lookup","POST",{ids:[source]}) as Doc[];
          const doc=docs.find(x=>x.id===source);
          if(!doc||doc.newest!==source)throw Error("editor_save_conflict");
          if(e.closed||!same(before.binding,(await e.sync()).binding))throw Error("STALE_DOCUMENT");
          if(doc.sharedTeam){
            share({team:doc.sharedTeam,doc:"",source:""});
            return;
          }
        }
        reviewShare({binding:before.binding,save:!source||e.unsaved||!e.versionBase});
      });
    }finally{proposing.current=false;}
  }
  const savePlace=e.needsSave ? d.saveSpace : d.current?.workspace??d.saveSpace;
  async function confirmShare(){
    if(!shareCheck||locked||proposing.current)return;
    proposing.current=true;
    reviewShare(undefined);
    try{
      const current=await e.sync();
      if(!active||e.closed||current.composition||e.pendingSave||!same(shareCheck.binding,current.binding))
        throw Error("STALE_DOCUMENT");
      if(!shareCheck.save){await inviteSaved();return;}
      if(e.source&&e.versionBase){await saveCurrent(true);return;}
      setSharingAfterSave(true);
      setSaveMode("first");
      pickPlace(savePlace);
      setSaveName(e.name);
    }catch(err){if(!e.closed)await d.work(async()=>{throw err;});}
    finally{proposing.current=false;}
  }
  async function inviteSaved(){
    const source=e.source;
    if(!share||!source||e.unsaved||e.pendingSave)return;
    await d.work(async()=>{
      const before=await e.sync();
      if(before.composition||before.dirty||e.unsaved||before.binding.hostVersion!==source)throw Error("UNSAVED_CHANGES");
      const link=await bindShare(d.teamClient,{source});
      const after=await e.sync();
      if(e.closed||after.composition||after.dirty||e.unsaved||!same(before.binding,after.binding))throw Error("UNSAVED_CHANGES");
      share(link);
    });
  }
  const [copiedTransfer,setCopiedTransfer]=useState<Control["transfer"]|null>();
  const [selectedLine,selectLine]=useState<string>();
  const [openAfterCopy,setOpenAfterCopy]=useState(false);
  const [retrySave,setRetrySave]=useState(false);
  const [options,setOptions]=useState(false);
  const [history,setHistory]=useState<string>();
  async function saveCurrent(invitations=false){
    const saved=await d.save();
    setRetrySave(!saved);
    if(saved&&invitations)await inviteSaved();
  }
  function requestSave(){
    setSharingAfterSave(false);
    setSaveMode("first");
    if(e.pendingSave || (e.versionBase && e.source))void saveCurrent();
    else {pickPlace(savePlace);setSaveName(e.name);}
  }
  function showNameDialog(mode:"copy"|"rename"|"first"){
    setOptions(false);setOpenAfterCopy(false);setSharingAfterSave(false);
    setSaveMode(mode);pickPlace(savePlace);
    setSaveName(mode==="copy"?e.name.replace(/\.hwpx?$/i," 사본.hwpx"):e.name);
  }
  const canOpen=active&&!locked&&!d.chooser&&!e.pendingSave&&!state?.composition&&saveName===undefined;
  useHostSave(frame,e.session.editorOrigin,e.session.sessionId,
    active && !saveDisabled && saveName===undefined ? requestSave : undefined,
    canOpen&&e.caps?.notes.includes("host-open-request-v1")
      ? file=>d.choose(file&&d.importLocal?file:"open") : undefined,
    active&&!locked&&!d.chooser&&!e.pendingSave&&!state?.composition&&saveName===undefined
      ? ()=>showNameDialog(e.versionBase&&e.source?"copy":"first") : undefined);
  const stored = d.current || d.links.find(l=>l.id===e.source);
  const latest=useNewEdition(d,e,active);
  const newer=latest && !e.saving && !e.pendingSave && !e.review;
  useEffect(()=>{
    if (e.unchanged && d.links.some(l=>l.id===e.source && l.latest && l.latest.id!==e.source))
      e.clearSavedMatch();
  },[e,e.unchanged,e.source,d.links]);
  const destination = d.current ? d.destination : "업무공간";
  const confirmed=d.current?.final ? d.current : d.docs.find(f=>f.id===d.current?.confirmed);
  const versionLabel = !e.name ? "" : e.needsSave ? "복원한 임시본 · 정식 저장 전" :
    newer ? (stored?"현재 v"+stored.version:"기존 판본")+(e.unsaved?" 편집 중":"") :
    e.unchanged ? (stored?"v"+stored.version+" · ":"")+"저장본과 변경 없음" : e.unsaved ? "저장 전"+(stored?" · 마지막 저장본 v"+stored.version:"")
    : stored ? destination+" · v"+stored.version+" 저장됨"+(d.current?.final?" · 확정본":"") : "";
  const notice = e.working ? "문서를 확인하고 있습니다." : e.message;
  const saveSummary = e.name && !e.working && (!selected || !e.selection?.hint) &&
    (!notice || e.noticeInDetails) && !state?.source?.conversionRequired
    ? e.unsaved && !e.unchanged ? "저장되지 않은 변경사항" : e.source ? "저장 완료" : "새 문서"
    : undefined;
  const warning=e.saving?"":e.invalid||e.saveError;
  return (
    <>
      <aside
        className={"onedit-pane" + (active ? "" : " tucked")}
        data-editor-ready={e.connected?"true":"false"}
        aria-label="한글 문서 편집기"
        aria-hidden={!active}
        inert={!active||!!d.candidate||!!d.standby}
        onDragOver={ev=>{
          if(!ev.dataTransfer.types.includes("Files"))return;
          ev.preventDefault();
          ev.dataTransfer.dropEffect=canOpen&&d.importLocal?"copy":"none";
        }}
        onDrop={ev=>{
          if(!ev.dataTransfer.types.includes("Files"))return;
          ev.preventDefault();
          const files=ev.dataTransfer.files;
          if(canOpen&&d.importLocal&&files.length===1&&isFile(files[0].name))d.choose(files[0]);
        }}
      >
        {d.standby!==e&&<div className={"editor-status" + (warning ? " warn" : "")}>
          <button className="mobile-back" aria-label="대화로 돌아가기" onClick={() => d.show(false)}>
            <Icon name="chat" size={16} />대화
          </button>
          {d.shrinkPages && !selected && !e.pin && !d.intent &&
            <button className="use-selection" disabled={locked} onClick={d.shorten}
              title="한 쪽 분량으로 다듬는 요청을 대화 입력창에 넣습니다">{d.shrinkPages}쪽 · 한 쪽으로 줄이기</button>}
          {weekly && !selected && !e.pin && d.intent!=="working" && (
            <button className="use-selection" disabled={locked || state?.readonly || !!e.pendingSave}
              onClick={()=>void d.withSummary()} title="첫 장 요약을 저장하고 부서별 원본을 붙여 내려받습니다">
              <Icon name="download" size={15}/>{!e.unsaved && e.source?"요약 포함 취합":"요약 저장·취합"}
            </button>
          )}
          {d.memoTarget?.editor===e && <Modal title="메모 추가" close={()=>d.setMemoTarget(undefined)}>
            <form onSubmit={event=>{
              event.preventDefault();
              const target=d.memoTarget;
              const text=String(new FormData(event.currentTarget).get("memo")??"").trim();
              if(!text||!target||target.editor!==e)return;
              d.setMemoTarget(undefined);
              void d.work(()=>e.createMemo(target.binding,target.revision,text));
            }}>
              <label>검토 메모<textarea autoFocus name="memo" required maxLength={4000} rows={4} style={{width:"100%"}}/></label>
              <button type="submit" className="primary" disabled={locked}>메모 넣기</button>
            </form>
          </Modal>}
          {active&&supportsMemos(e.caps)&&!state?.readonly&&!e.review&&!e.pin&&
            (e.batch?<BatchDialog batch={e.batch} disabled={locked||!!e.operation||!!e.pendingSave} check={i=>void d.work(()=>e.reviewMemo(i))}
              finish={()=>void d.work(async()=>{e.batch=undefined;})}/>:<MemoPicker create={e.canCreateMemo&&state?.hasSelection?d.beginMemo:undefined} client={e.client} disabled={locked||!!e.pendingSave||!!e.operation} pick={m=>d.capture(undefined,m)}/>)}
          {selected && (["edit","ask"] as const).map(mode=>
            <button key={mode} className="use-selection direct-selection" title={e.selection?.hint}
              disabled={locked||e.selection?.disabled||e.selection?.status?.[mode==="edit"?"canEdit":"canAsk"]===false}
              onPointerDown={ev=>ev.preventDefault()} onClick={()=>d.capture(undefined,undefined,mode)}>
              {mode==="edit"?"AI로 수정":"질문하기"}
            </button>)}
          {e.invalid===friendly.editor_reference_changed && e.connected && !e.recoveryRequired && <button className="secondary" disabled={busy}
            onClick={()=>void d.work(()=>e.recheck())}>다시 확인</button>}
          <EditorStatus summary={saveSummary}
            alert={!e.saving&&!!(warning||e.draftIssue)} urgent={!!(e.saving||newer||e.needsSave||e.operation||e.pendingSave)}>
            {newer&&<strong className="new-edition">새 저장본 v{latest.version} · </strong>}
            {e.saving?<span title={e.saving}>저장 중</span>:warning ? <>{warning} {e.invalid&&e.trace && <small>작업번호 {e.trace}</small>}</> : <>
              {selected&&e.selection?.hint&&<small>{e.selection.hint} </small>}
              {versionLabel && <span className="stored-version" data-short={e.unchanged?"변경 없음":e.unsaved?"미저장":"v"+stored?.version}>
                {versionLabel}{(e.draftLabel||(!newer && notice))?" · ":""}</span>}
              {e.draftLabel && <small className="checkpoint-note">{e.draftLabel}{notice?" · ":""}</small>}
              {!e.draftIssue && (!newer || e.working) && (notice || (!versionLabel && !e.draftLabel && !selected && !e.pin && "글을 선택하면 채팅에서 수정하거나 질문할 수 있습니다."))}
            </>}
          </EditorStatus>
          {d.retryOpen && <button className="secondary" disabled={busy||d.blocked}
            onClick={()=>void d.retryOpen?.()}>다시 연결</button>}
          {e.source&&(newer||e.draftIssue||e.privateRecovery)&&!e.working&&!e.pendingSave&&<>
            <button className="secondary" disabled={locked} onClick={()=>d.setConflict(e.session.sessionId)}>변경 비교</button>
            {newer&&!e.unsaved&&<button className="secondary" disabled={locked} onClick={()=>void d.openNewest(latest)}>최신본 열기</button>}
            {e.privateRecovery&&<button className="secondary" disabled={locked} onClick={()=>void d.openRecovery(e.privateRecovery!)}>개인 복구본 열기</button>}
          </>}
          {e.operation && !e.working && (
            <button className="secondary" onClick={() => void d.work(() => e.recover())}>
              적용 결과 확인
            </button>
          )}
          {e.lastEdit && (e.lastEdit.label==="실행 취소됨" ?
            <button className="icon-btn" aria-label="다시 실행" title="AI 수정 다시 실행" disabled={locked || !state?.canRedo}
              onClick={()=>void d.work(()=>e.history("redo"))}><Icon name="redo" size={16}/></button> :
            <button className="icon-btn" aria-label="AI 수정 실행 취소" title="AI 수정 실행 취소" disabled={locked || !state?.canUndo}
              onClick={()=>void d.work(()=>e.history("undo"))}><Icon name="undo" size={16}/></button>)}
          {e.name && !e.caps?.notes.includes("host-open-request-v1") && <button className="icon-btn" aria-label="불러오기" title="불러오기" disabled={locked} onClick={()=>d.choose("open")}>
            <Icon name="folder" size={16}/>
          </button>}
          <button className="icon-btn receive" aria-label="한글 파일 받기" title="한글 파일 받기" disabled={locked} onClick={()=>void d.download()}>
            <Icon name="download" size={16}/>
          </button>
          {share&&<button className="icon-btn" aria-label="파일 공유" title={e.pendingSave?"저장 결과를 먼저 확인하세요":"파일 공유"}
            disabled={locked||!!e.pendingSave} onClick={()=>void prepareShare()}><Icon name="people" size={18}/></button>}
          <div className="doc-save-group">
          <button
            className="primary"
            disabled={saveDisabled}
            onClick={requestSave}
          >
            {e.pendingSave && !e.working ? "저장 확인" : retrySave&&e.saveError?"다시 저장":"저장"}
          </button>
          {e.versionBase && e.source && <div style={{position:"relative"}} onBlur={ev=>{
            if(!ev.currentTarget.contains(ev.relatedTarget))setOptions(false);
          }} onKeyDown={ev=>{if(ev.key==="Escape")setOptions(false);}}>
            <button className="icon-btn" aria-label="저장 옵션" title="저장 옵션" disabled={locked||!!e.pendingSave}
              aria-expanded={options} onClick={()=>setOptions(!options)}><Icon name="down" size={15}/></button>
            {options && <div className="doc-save-options">
              {d.importLocal&&<button onClick={()=>{setOptions(false);setHistory(e.source);}}>버전 기록</button>}
              {[true,false].map(copy=><button key={String(copy)} disabled={locked||!!e.pendingSave}
                onClick={()=>showNameDialog(copy?"copy":"rename")}>{copy?"사본으로 저장":"이름 변경"}</button>)}
            </div>}
          </div>}
          </div>
          {active&&d.current?.weeklyPlan&&!newer&&!e.review&&
            <EditorHandoff key={d.current.id} doc={d.current} client={d.teamClient}
              disabled={locked||!!(e.unsaved&&!e.unchanged||e.pendingSave||e.needsSave||e.saving||e.operation||warning)}/>}
          <DocumentControls d={d} closeDisabled={e.working || busy}/>
        </div>}
        {active&&d.transfer&&d.transfer.source===e.source&&!e.review&&<div className="organize-actions" style={{flexWrap:"wrap"}}>
          <span style={{maxWidth:"45%",overflow:"hidden",whiteSpace:"nowrap",textOverflow:"ellipsis",userSelect:"text"}} title={d.transfer.text}>{d.transfer.text}</span>
          <button className="secondary" disabled={locked} onClick={async()=>{
            const selected=d.transfer;
            if(!selected||selected.source!==e.source)return;
            try{
              await navigator.clipboard.writeText(selected.text);
              setCopiedTransfer(selected);
            }catch{setCopiedTransfer(null);}
          }}>문구 복사</button>
          <button className="secondary" onClick={()=>d.setTransfer(undefined)}>닫기</button>
          <small role="status">{copiedTransfer===d.transfer?"복사했습니다. 최신본에서 바꿀 부분만 선택해 붙여넣으세요.":copiedTransfer===null?"문구를 직접 선택해 복사하세요.":"사본에서 가져온 문구입니다. 아직 반영되지 않았습니다."}</small>
        </div>}
        <div className="frame-stage">
          <iframe
            title="온편집"
            loading="eager"
            ref={frame}
            referrerPolicy="no-referrer"
            sandbox={editorSandbox(e.printAllowed)}
            allow={editorFeatures}
          />
          {(d.starting || !e.name) && (
            <div className="editor-placeholder">
              <Icon name="file" size={34} />
              <b>
                {d.starting
                  ? "온편집을 열고 있습니다"
                  : e.working
                    ? "미리보기를 준비하고 있습니다"
                    : "문서를 선택하세요"}
              </b>
              {!d.starting && !e.working && (
                <button className="secondary" onClick={() => d.choose("open")}>
                  불러오기
                </button>
              )}
            </div>
          )}
        </div>
      </aside>
      {d.conflict===e.session.sessionId&&!e.working&&<ConflictCopy d={d} e={e} copy={(openLatest,line)=>{
        selectLine(line);
        setOpenAfterCopy(openLatest);setSharingAfterSave(false);setSaveMode("copy");pickPlace("");setSaveName(e.name.replace(/\.hwpx?$/i," 사본.hwpx"));
      }}/>}
      {active&&shareCheck&&<Modal title="파일 공유 시작" variant="member-invite" close={()=>reviewShare(undefined)}>
        <div className="panel-body team-panel">
          <div className="invite-scope">
            <strong><Icon name="file" size={18}/>{e.name}</strong>
            <p>이 파일과 이후 저장본만 공유합니다. 다른 파일과 개인 대화는 포함되지 않습니다.</p>
          </div>
          <p>{shareCheck.save?"문서를 저장하고 ":""}공유 문서로 등록합니다. 회원 초대나 링크 발급은 다음 화면에서 선택하세요.</p>
          <small>기존 파일의 AI 설정은 유지됩니다. 새 공동 저장본은 AI 검색·첨부가 기본 제한되며, 공유 관리에서 저장본별로 모델 사용을 허용할 수 있습니다.</small>
          <div className="organize-actions">
            <button className="secondary" data-initial-focus onClick={()=>reviewShare(undefined)}>취소</button>
            <button className="primary" disabled={locked} onClick={()=>void confirmShare()}>{shareCheck.save?"저장하고 공유 시작":"공유 시작"}</button>
          </div>
        </div>
      </Modal>}
      {history&&history===e.source&&<Modal title="버전 기록" variant="doc-library" close={()=>setHistory(undefined)}>
        <EditorHistory source={history} read={d.read} locked={!!(locked||e.unsaved||e.pendingSave)} changed={(rows,restored)=>{
          if(restored)setHistory(undefined);
          d.changedHistory(rows,restored);
        }}/>
      </Modal>}
      {saveName!==undefined && <Modal title={separate?"사본으로 저장":saveMode==="rename"?"이름 변경":"문서 저장"} variant="organize" close={()=>{if(!e.working)setSaveName(undefined);}}>
        <form className="panel-body" onSubmit={async ev=>{
          ev.preventDefault();
          if(saveMode!=="first" && !renamed && !e.pendingSave)return;
          const original=separate&&openAfterCopy?e.source:undefined;
          if(await d.save(saveName,renamed && !separate,d.importLocal&&saveMode!=="rename"?{workspace:place,shared:sharedPlace}:undefined)){
            setRetrySave(false);
            setSaveName(undefined);
            if(original){
              setOpenAfterCopy(false);
              try{
                const rows=await d.read("/files/"+original+"/versions","GET",undefined) as Doc[];
                if(rows[0]&&!e.closed&&!e.unsaved)await d.afterCopy(rows[0].id,rows[0].name,selectedLine);
              }catch{await d.work(async()=>{e.message="사본을 저장했습니다. 최신본은 업무공간에서 다시 열어 주세요.";});}
            }else if(sharingAfterSave)await inviteSaved();
          }
        }}>
          <label>파일명<input data-initial-focus required maxLength={200} value={saveName}
            disabled={e.working || !!e.pendingSave} onChange={ev=>setSaveName(ev.target.value)}
            onFocus={ev=>ev.target.select()}/></label>
          {d.importLocal&&saveMode!=="rename"&&<>
            <label>저장 위치<select className="save-location" value={place} disabled={e.working||!!e.pendingSave||e.templateCopy}
              onChange={ev=>pickPlace(ev.target.value)}><WorkspaceOptions spaces={d.spaces??[]}/></select></label>
            {sharedPlace&&<p role="status">이 업무공간 구성원에게 문서와 이후 저장본이 공유됩니다.</p>}
          </>}
          {stored && saveMode==="rename" && <small>{destination}에 새 버전으로 저장{confirmed?" · 확정본 v"+confirmed.version+" 유지":d.current?.confirmed?" · 기존 확정본 유지":""}</small>}
          {separate && <small>기존 문서와 버전은 그대로 두고 새 파일로 저장합니다.</small>}
          {saveMode!=="first" && !renamed && <small>현재 문서와 다른 이름을 입력하세요.</small>}
          {e.saving?<p role="status">{e.saving}</p>:e.invalid && <p role="alert">{e.invalid}</p>}
          <div className="organize-actions">
            <button className="secondary" type="button" disabled={e.working} onClick={()=>setSaveName(undefined)}>취소</button>
            <button className="primary" type="submit" disabled={e.working || !saveName.trim() || (saveMode!=="first" && !renamed && !e.pendingSave)}>{e.pendingSave?"저장 확인":sharingAfterSave?"저장 후 공유":separate?"사본으로 저장":"저장"}</button>
          </div>
        </form>
      </Modal>}
      {e.review && !(e.working && e.openingDirect) && <Review key={e.review.grant?.reviewId} d={d} e={e} />}
      {active&&e.staleDraft&&!e.working&&<StaleRecovery d={d} e={e} stale={e.staleDraft}/>}
      {e.candidates && !e.review && <Modal title="바꿀 위치 선택" close={()=>{e.clearSelection();}}>
        <div className="panel-body">
          <p>{e.candidates.change.before} → {e.candidates.change.after} · 선택한 한 곳만 수정합니다.</p>
          {e.candidates.partial && <small>확인 가능한 일부 문단입니다. 원하는 위치가 없으면 본문에서 직접 선택하세요.</small>}
          {e.candidates.matches.map((match,i)=><button key={i} className="doc-line" disabled={locked}
            onClick={()=>void d.work(()=>e.previewChange(match))}>
            <span><small>{match.kind==="body"?"본문":"표"} 문단 {match.ordinal}</small>
              {match.text.slice(Math.max(0,match.offset-50),match.offset)}<mark>{e.candidates!.change.before}</mark>
              {match.text.slice(match.offset+e.candidates!.change.before.length,match.offset+80)}
            </span>
          </button>)}
        </div>
      </Modal>}
      {e.window && !e.review && <Find d={d} e={e} />}
    </>
  );
}
function DocumentControls({d,closeDisabled,shared=false}:{d:Control;closeDisabled:boolean;shared?:boolean}) {
  const view=d.solo?"분할 보기로 돌아가기":"문서만 보기";
  return <div className="document-controls" role="group" aria-label="편집창 조작">
    <button className="icon-btn" aria-label="편집창 접기" title="편집창 접기 · 문서는 열린 상태로 유지됩니다" onClick={d.toggle}>
      <Icon name="minimize" size={17}/>
    </button>
    <button className="icon-btn" aria-label={view} title={view} onClick={()=>d.setSolo(!d.solo)}>
      <Icon name={d.solo?"collapse":"expand"} size={17}/>
    </button>
    <button className={"icon-btn doc-close"+(shared?" joint-close":"")} aria-label="문서 닫기" disabled={closeDisabled}
      title={shared?"나만 문서 닫기 · 다른 사람의 편집은 계속됩니다":"문서 닫기"}
      onClick={()=>void (shared?d.leaveTeam():d.departure())}>
      <Icon name="cross" size={17}/>
    </button>
  </div>;
}
export function Documents({ d, busy,share }: ShareAction & { d: Control; busy: boolean }) {
  if (!d.enabled) return null;
  const panel=d.shared??d.candidate;
  return (
    <>
      {d.chooser==="open"||d.chooser==="library"?<OpenDocument d={d}/>:d.chooser && <DocumentChooser d={d} />}
      {d.visible && !d.editor && !d.shared && !d.chooser && <DocumentChooser d={d}/>}
      {panel && <TeamPanel key={panel.sessionId} editor={panel}
        sharing={d.shared?.target.owner && !d.shared.ended && <GuestLink key={d.shared.target.doc.id} client={d.teamClient} target={d.shared.target}/>}
        controls={d.shared&&<DocumentControls d={d} shared closeDisabled={d.blocked}/>} visible={d.visible&&!d.candidate} busy={busy}
        openFile={d.shared?.target.handoff&&!d.chooser?()=>d.choose("open"):undefined}
        hide={()=>d.show(false)} focus={d.focusShared} leave={()=>void d.leaveTeam()}
        retry={()=>void d.teamClient.openPanel?.(d.shared!.target)}/>}
      {[d.editor,d.standby].map(frame=>frame&&<WorkPanel share={share} key={frame.session.sessionId} e={frame} d={d} busy={busy} />)}
    </>
  );
}
