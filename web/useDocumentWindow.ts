import {flushSync} from "react-dom";
import {useEffect, useReducer, useRef, useState} from "react";
import type {Chat} from "./chatTypes";
import {canPrepareEditor} from "./editorResources";
import {Editor, explain, type Choice, type DraftLocation, type HostAccess} from "./onedit";
import type {SharedEditor} from "./TeamPanel";
import {closeCondition, confirmDraftClose, needsUnloadWarning} from "./documentClose";

export type WindowOptions = {
  saveSpace:string;
  enabled: boolean;
  chatVisible: boolean;
  signingOut: boolean;
  common?: boolean;
  chat: Chat | null;
  auth: HostAccess;
  issue: (s: string) => void;
  prepare: () => void;
  releaseScope:()=>void;
  ensureChat: (standalone?:boolean, resume?:string,space?:string) => Promise<string>;
};

type WindowEvents = {
  scope:string;
  refreshDesk:()=>void;
  dismissChooser:()=>void;
  resetDocumentIntent:()=>void;
  onLeave:(keepWriting:boolean)=>void;
};

type WarmEditor = {
  frame?:Editor;
  ready:Promise<Editor>;
  begin:()=>void;
  attach:(element:HTMLIFrameElement)=>void;
  cancel:()=>Promise<void>|undefined;
};

export const narrow = () => matchMedia("(max-width:1100px)").matches;

// The standby frame is also used when staging a replacement. Only the
// matching slot may attach, cancel or release an unclaimed preview.
function useEditorPreload(o:WindowOptions, owner:string, e:Editor|null, shared:SharedEditor|undefined,
  opening:{current:boolean}, redraw:()=>void) {
  const available=o.enabled;
  const [standby, setStandby] = useState<Editor|null>(null);
  const warm = useRef<WarmEditor|null>(null);
  const [generation,rearm]=useReducer((v:number)=>v+1,0);
  // Moving a file or revoking discovery can advance the account permission
  // epoch. Retire just the unbound preview while the old grant still works.
  async function changeFileAccess<T>(apply:()=>Promise<T>):Promise<T>{
    const slot=warm.current;
    if(!slot||opening.current)return apply();
    const released=slot.cancel();
    try{
      if(released)await Promise.race([released,new Promise(resolve=>setTimeout(resolve,800))]);
      return await apply();
    }finally{rearm();}
  }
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
      const released=slot.frame?.close();
      rejectReady(err);
      if(warm.current===slot){warm.current=null;setStandby(null);}
      return released;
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
        return fail(Error("편집 연결이 취소됐습니다."));
      },
    };
    warm.current=slot;
    return ()=>{
      if(warm.current===slot)slot.cancel();
    };
  },[available,e,blockWarm,o.auth.apiRoot,owner,o.signingOut,generation]);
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
  },[available,e,shared,o.auth.apiRoot,owner,o.chatVisible,o.signingOut,generation]);
  return {standby,setStandby,warm,changeFileAccess};
}

// Visibility, mounting and departure are independent of the chat's intent.
// Hiding a panel keeps the frame alive. Only a successful departure clears it.
export function useDocumentWindow(o:WindowOptions, events:WindowEvents) {
  const {scope,refreshDesk,dismissChooser,resetDocumentIntent,onLeave}=events;
  const [e, setEditor] = useState<Editor | null>(null);
  const [candidate,setCandidate]=useState<SharedEditor>();
  const [shared, setShared] = useState<SharedEditor>();
  const [visible, show] = useState(false);
  const [solo, setSolo] = useState(false);
  useEffect(()=>{
    if (!solo) return;
    const screen = matchMedia("(max-width:1100px)");
    const restore = () => { if (screen.matches) setSolo(false); };
    restore();
    screen.addEventListener("change",restore);
    return ()=>screen.removeEventListener("change",restore);
  },[solo]);
  const [starting, start] = useState(false);
  const [, redraw] = useReducer((v: number) => v + 1, 0);
  const waiting = useRef<Choice | "blank" | null>(null);
  const [failedOpen,setFailedOpen]=useState<{editor:Editor;id:string;name:string}>();
  const opening=useRef(false);
  const available = o.enabled;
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
  const {standby,setStandby,warm,changeFileAccess}=useEditorPreload(o,owner,e,shared,opening,redraw);
  useEffect(()=>{
    if(candidate&&(!available||candidate.account!==owner||!e)){
      void candidate.close();
      setCandidate(undefined);
    }
  },[available,owner,candidate,e]);
  const returning=useRef<{editor:Editor; mount:(frame:HTMLIFrameElement)=>void;
    decide?:(location?:DraftLocation)=>void}|undefined>(undefined);
  useEffect(()=>()=>{returning.current?.decide?.();returning.current?.editor.close();},[owner,shared,available]);
  useEffect(()=>{
    if (!e || !o.common || !o.chat) return;
    const hidden=()=>{
      if (document.visibilityState==="hidden" && e.unsaved && e.canBackUp && !e.working)
        void e.flushDraft().catch(()=>{});
    };
    document.addEventListener("visibilitychange",hidden);
    return ()=>document.removeEventListener("visibilitychange",hidden);
  },[e,o.common,o.chat?.id]);
  useEffect(() => {
    if (!e) return;
    const warn = (event: BeforeUnloadEvent) => {
      if (needsUnloadWarning(e)) {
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

  const departing=useRef(false);
  async function departure(keepWriting=false) {
    if(departing.current)return false;
    departing.current=true;
    try{return await finishDeparture(keepWriting);}
    finally{departing.current=false;}
  }
  async function finishDeparture(keepWriting:boolean) {
    if (shared) {
      if(!await shared.leave()){
        if(shared.leaveBlocked)show(true);
        return false;
      }
      setShared(undefined);
    }
    switch (closeCondition(e,starting)) {
      case "busy":
        o.issue("문서 작업이 끝난 뒤 이동하세요.");
        return false;
      case "unknown":
        if (!window.confirm("작업 결과가 확인되지 않았습니다. 닫으면 저장하지 않은 편집 내용을 잃을 수 있습니다. 그래도 닫을까요?")) return false;
        break;
      case "discard":
        if (!window.confirm("마지막으로 보관한 이후의 변경 내용은 사라집니다. 별도 다운로드 없이 닫을까요?")) return false;
        break;
      case "checkpoint":
        try {
          if (!e || !await confirmDraftClose(e,o.issue,message=>window.confirm(message))) return false;
        } catch (err) { o.issue(explain(err)); return false; }
        break;
    }
    // Remove the visible frame and split-pane state in one commit before
    // teardown can blank the iframe. The unmount effect retires the session.
    flushSync(()=>{
      setFailedOpen(undefined);
      setEditor(null);
      setSolo(false);
      show(false);
      onLeave(keepWriting);
      dismissChooser();
    });
    if(e)refreshDesk();
    return true;
  }

  function reveal() {
    o.prepare();
    show(true);
    dismissChooser();
  }
  function toggle(openBlank:()=>void) {
    setSolo(false);
    if (visible) return show(false);
    if (shared || e) return reveal();
    openBlank();
  }

  // Keep the current document in place until the staged frame has connected
  // and the caller has checked the handoff or confirmed the recovered draft.
  function mountReplacement(frame:Editor) {
    return new Promise<void>((resolve,reject)=>{
      returning.current={editor:frame,mount:element=>{void frame.connect(element).then(resolve,reject);}};
      setStandby(frame);
    });
  }
  function clearReplacement() {
    returning.current=undefined;
    setStandby(null);
  }
  async function requestRecovery(frame:Editor) {
    const stage=returning.current;
    if(!stage || stage.editor!==frame)throw Error("editor_draft_conflict");
    try {
      return await new Promise<DraftLocation|undefined>(resolve=>{
        stage.decide=resolve;
        redraw();
      });
    } finally {stage.decide=undefined;}
  }
  function decideRecovery(frame:Editor,location?:DraftLocation) {
    if(returning.current?.editor===frame)returning.current.decide?.(location);
  }
  function activateShared(next:SharedEditor) {
    setCandidate(undefined);
    setEditor(null);
    setShared(next);
    setSolo(false);
    reveal();
  }
  function activatePersonal(next:Editor) {
    clearReplacement();
    setShared(undefined);
    setEditor(next);
    setSolo(false);
    reveal();
  }
  function claimPreloaded() {
    const slot=warm.current;
    if(!slot)return;
    slot.begin();
    return slot.ready.then(frame=>{
      if(warm.current!==slot)throw Error("editor_session");
      warm.current=null;
      return frame;
    });
  }
  function releaseEditor() {
    e?.close();
    setEditor(null);
  }

  const openingAt=useRef(0);
  async function startEditor(choice:Choice|"blank",standalone:boolean,resumeChat?:string,space?:string,onShown?:()=>void) {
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
            onShown?.();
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
      onShown?.();
    } catch (err) {
      opening.current=false;
      start(false);
      o.releaseScope();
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
        o.releaseScope();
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
        o.releaseScope();
        setEditor(null);
        show(false);
      }
    });
  }

  return {
    e, shared, candidate, standby, owner, starting, opening, redraw,
    visible, solo, show, setSolo, reveal, toggle, departure, releaseEditor,
    startEditor, retryOpen, changeFileAccess, attach, mountReplacement, clearReplacement, decideRecovery,
    setCandidate, activateShared, activatePersonal, start, requestRecovery, claimPreloaded,
  };
}
