import { useEffect, useReducer, useRef, useState } from "react";
import type { Chat, Doc, Turn } from "./chatTypes";
import { Editor, explain, hostApi, type HostAccess, type Choice, type Link, type DeskItem, type Pin, type ModelSelection, type WorkingEdit } from "./onedit";
import {weeklyBundle} from "./WeeklyCompilation";
import { Icon, Modal } from "./ui";
import { parseScope } from "./forms";
import { FormReview } from "./FormReview";
import { publicReport, REPORT_STYLE, onePageReview, reportFit, reportProblem, type Report } from "./publicReport";
import { SkillLibrary, SkillDraft, type WritingChoice, type WritingFiles } from "./WritingSkills";
import type { TemplateFile } from "./onedit";
import { PressEditor } from "./PressEditor";
import { cellsFor, layouts, pressDraft } from "./pressRelease";

declare const __ONEDIT_REPORT__: boolean;

type Intent = "compose" | "report" | "file" | "form" | "working" | WritingChoice | null;
type Send = { context?: ModelSelection; pin?: Pin; editor?: Editor; writingMode?:"off"|"auto"; layoutPin?:string };
type Options = {
  enabled: boolean;
  common?: boolean;
  chat: Chat | null;
  auth: HostAccess;
  docs: Doc[];
  writingFiles: WritingFiles;
  suggestDraft: () => void;
  issue: (s: string) => void;
  source: (turn: string, id: number) => void;
  focus: () => void;
  prepare: (keepTarget?:boolean, openPane?:boolean) => void;
  refresh: () => Promise<void>;
  ensureChat: () => Promise<string>;
  download: (b: Blob, name: string) => void;
};
const narrow = () => matchMedia("(max-width:960px)").matches;
const weeklyProof = (t?:Turn) => t?.receipts?.find(r=>r.writingSkill?.key==="weekly-compilation")?.writingSkill;
const weeklyParts = (t?:Turn) => weeklyProof(t)?.submissions;
function reportPreview(turn:Turn):Report {
  const report=publicReport(turn);
  if (weeklyParts(turn)?.length) report.onePage="summary";
  return report;
}
const isFile = (name: string) => /\.hwpx?$/i.test(name);
const notes: Record<string, string> = {
  HEADING_PRESENTATION: "제목은 글자 크기와 굵기로 구분합니다. 자동 목차는 만들지 않습니다.",
  LITERAL_LIST_MARKERS: "목록 기호와 번호는 자동 번호 대신 글자로 표시합니다.",
  REPORT_PRESENTATION: "온편집의 기본 보고서 서식을 사용합니다.",
};
const title = (t: Turn) =>
  t.answer
    .trim()
    .split("\n")[0]
    .replace(/^#+\s+/, "")
    .slice(0, 70);

export function useDocuments(o: Options) {
  const [editor, setEditor] = useState<Editor | null>(null);
  const [visible, show] = useState(false);
  const [chooser, choose] = useState<boolean|"skill"|"weekly">(false);
  const [off, setOff] = useState(false);
  const [starting, start] = useState(false);
  const [, redraw] = useReducer((v: number) => v + 1, 0);
  const [intent, setIntent] = useState<Intent>(null);
  const [range,setRange] = useState("1");
  const instance = useRef("");
  const [links, setLinks] = useState<Link[]>([]);
  const [desk, setDesk] = useState<DeskItem[]>([]);
  const [deskRevision, refreshDesk] = useReducer((n:number)=>n+1,0);
  const detached=useRef("");
  const [composed, mark] = useState("");
  const waiting = useRef<Choice | null>(null);
  const available = o.enabled;
  const e = editor;
  const scope=o.writingFiles.workspace;
  const [templates,listTemplates]=useState<TemplateFile[]>([]);
  const [layoutSource,rememberLayout]=useState<{turn:string;handle:string}>();
  const [templateError,templateIssue]=useState("");
  const [revision,reloadTemplates]=useReducer((n:number)=>n+1,0);
  const needsTemplates=!!o.chat?.turns.some(t=>t.receipts?.some(r=>r.writingSkill||r.writingSkills?.length));
  const templateFiles=o.writingFiles.originals.map(f=>f.id).join(",");
  useEffect(()=>{
    let live=true;
    listTemplates([]);templateIssue("");
    if (!available || !needsTemplates) return;
    hostApi<TemplateFile[]>(o.auth,"templates",{workspace:scope}).then(items=>{
      if(live)listTemplates(items);
    }).catch(err=>{if(live)templateIssue(explain(err));});
    return ()=>{live=false;};
  },[available,needsTemplates,o.auth.apiRoot,scope,revision,templateFiles]);
  useEffect(() => {
    setLinks([]);
    setDesk([]);
    const chat = o.chat?.id;
    if (!chat || !available) return;
    let cancelled = false;
    if(o.common) void hostApi<DeskItem[]>(o.auth,"resume-list",{chat})
      .then(rows=>{if(!cancelled)setDesk(rows);})
      .catch(()=>{if(!cancelled)o.issue("이 대화의 마지막 작업 문서를 확인하지 못했습니다.");});
    hostApi<Link[]>(o.auth, "list", { chat })
      .then((rows) => {
        if (!cancelled) setLinks(rows);
      })
      .catch(() => {
        if (!cancelled) o.issue("대화에 저장한 문서 목록을 불러올 수 없습니다.");
      });
    return () => {
      cancelled = true;
    };
  }, [o.chat?.id, available, o.docs, o.common, deskRevision]);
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
  useEffect(() => {
    if (!e) return;
    const warn = (event: BeforeUnloadEvent) => {
      if (e.unsaved || e.working || e.operation || e.pendingSave) {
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
  async function departure() {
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
        if(!window.confirm("변경 내용을 계정 임시본으로 남기고 닫을까요? 정식 저장은 문서에서 저장을 눌러 주세요.")) return false;
        try { await e.run(()=>e.flushDraft()); }
        catch (err) { o.issue(explain(err)); return false; }
      } else if (!window.confirm("마지막으로 보관한 이후의 변경 내용은 사라집니다. 별도 다운로드 없이 닫을까요?")) return false;
    }
    if (e) refreshDesk();
    e?.close();
    setEditor(null);
    show(false);
    setOff(false);
    setIntent(null);
    choose(false);
    return true;
  }
  async function work(action: () => Promise<unknown>) {
    if (!e || e.working) return;
    try {
      await e.run(action);
    } catch (err) {
      if (!visible || narrow()) o.issue(explain(err));
    }
  }
  function reveal() {
    o.prepare();
    show(true);
    choose(false);
  }
  async function open(choice: Choice) {
    if (starting || e?.working) return;
    o.issue("");
    if (e?.operation) {
      reveal();
      return;
    }
    if (e && !e.connected) {
      reveal();
      o.issue("편집 연결이 끝났습니다. 현재 문서를 닫은 후 다시 여세요.");
      return;
    }
    if (e?.connected) {
      reveal();
      if ("resume" in choice && choice.resume?.version && e.name) {
        o.issue("현재 문서를 닫은 후 임시본을 여세요.");
        return;
      }
      if (
        ("answer" in choice && choice.id === e.sourceTurn) ||
        (!("answer" in choice) && !choice.template && choice.id === e.source)
      )
        return;
      setIntent(null);
      await work(() => e.prepare(choice));
      return;
    }
    start(true);
    try {
      const id = o.chat?.id || (await o.ensureChat());
      const fresh = await Editor.start(o.auth, id, redraw);
      waiting.current = choice;
      setIntent(null);
      reveal();
      setEditor(fresh);
    } catch (err) {
      start(false);
      o.issue(explain(err));
    }
  }
  function attach(frame: HTMLIFrameElement) {
    if (!e || e.closed || !waiting.current) return;
    const choice = waiting.current;
    waiting.current = null;
    e.connect(frame)
      .then(async () => {
        start(false);
        if (!e.closed) await work(() => e.prepare(choice));
      })
      .catch((err) => {
        start(false);
        if (!e.closed) {
          o.issue(explain(err));
          e.close();
          setEditor(null);
          show(false);
        }
      });
  }
  async function approve() {
    if (!e?.review) return;
    const keep = intent==="working" && e.review.kind==="edit";
    await work(async () => {
      await e.approve();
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
    if (typeof style==="object" && "template" in style.spec) o.suggestDraft();
    setIntent(style);
    o.prepare(typeof style==="object" && "key" in style.spec, false);
    o.focus();
    if (!e || narrow()) show(false);
  }
  function useChat() {
    setIntent(null);
    setOff(false);
    if (narrow()) show(false);
    o.prepare();
    o.issue("");
    o.focus();
  }
  function capture(target?: string) {
    if (!e) return;
    void work(async () => {
      await e.capture(target);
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
  async function save() {
    if (!e) return;
    await work(async () => {
      try {
        await e.save();
      } finally {
        await o.refresh();
      }
    });
  }
  const linkedTurn = e?.sourceTurn ?? (e?.source ? links.find(l=>l.id===e.source)?.turn : null);
  const weeklyTurn = o.chat?.turns.find(t=>t.id===linkedTurn && weeklyParts(t));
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
      const {file,report}=await weeklyBundle(o.auth,turn.workspace||"",parts,{id,version,turn:turn.id});
      await current();
      o.download(file,file.name);
      e.message="전체 요약 1쪽과 제출본 "+parts.length+"개를 묶어 총 "+report.pages+"쪽의 다운로드를 시작했습니다.";
    });
  }
  async function download() {
    if (!e) return;
    await work(async () => {
      const x = await e.export();
      try {
        o.download(new Blob([x.bytes], { type: "application/hwp+zip" }), e.name);
        e.message = "HWPX 다운로드를 시작했습니다. 내 자료에 저장하려면 저장을 누르세요.";
      } finally {
        await e.releaseExport(x);
      }
    });
  }
  function unpin() {
    detached.current=e?.state?.binding.documentInstanceId ?? "";
    if (e?.pin) void work(() => e.release());
    setIntent(null);
  }
  const current = e?.source ? o.docs.find((d) => d.id === e.source) : null;
  const pin = e?.pin;
  const openId=e?.state?.binding.documentInstanceId;
  // A visible, removable link; only the working window is read at send time.
  useEffect(()=>{
    if(!e || !openId || !o.common || !e.canLink || !e.name || e.working || e.review || pin || intent ||
       detached.current===openId || !(e.edited || e.needsSave || (e.source && current?.approved)) ||
       (e.source && !current?.pending && !current?.approved)) return;
    instance.current=openId;
    setRange("1");
    setIntent("working");
  },[e,openId,e?.edited,e?.needsSave,e?.working,e?.review,e?.name,current?.approved,current?.pending,pin,intent,o.common]);
  const attached = !!(pin || intent);
  const writing = intent && typeof intent === "object" ? intent : null;
  const missingFile = !!writing?.weekly && (writing.files.length!==o.writingFiles.files.length ||
    writing.files.some((id,i)=>id!==o.writingFiles.files[i]?.id)) || !!writing?.files.some(id=>{
    const files = id===writing.fromLibrary ? o.writingFiles.saved : o.writingFiles.files;
    return !files.some(f=>f.id===id);
  });
  const needsGrant = (!!pin || intent === "file" || intent === "form" || intent === "working") &&
    !!e?.source && !current?.approved && !current?.pending;
  const canPick = !pin && (!intent || !!writing || intent==="compose");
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
  async function beforeSend(id: string, retry?: Turn): Promise<Send> {
    if (!available) return {};
    if (retry) {
      const r=retry.receipts?.find(x=>x.writingMode || x.writingSkill || x.presentation || x.documentMode);
      const w=r?.writingSkill ?? r?.requestedWriting;
      if (w?.kind==="builtin" && w.selection!=="auto" && w.key && w.sha256)
        return {context:{mode:"compose",writing:{key:w.key,sha256:w.sha256}}};
      if (w?.kind==="draft" && w.template && w.example)
        return {context:{mode:"compose",writing:{template:w.template,example:w.example}}};
      if (w?.kind==="reference" && w.reference)
        return {context:{mode:"compose",writing:{reference:w.reference}}};
      if (r?.presentation===REPORT_STYLE) return {context:{mode:"compose",style:REPORT_STYLE}};
      if (r?.documentMode==="compose" && (!w || w.selection==="auto"))
        return {context:{mode:"compose"},writingMode:r.writingMode};
      return {writingMode:r?.writingMode};
    }
    const writingMode = off ? "off" : "auto";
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
    const context = await e.run(async () => {
      if (pin) return e.context(pin);
      if (intent === "working") return e.workingContext(range,instance.current);
      if (intent === "form") return e.formContext(parseScope(range),instance.current);
      return e.currentFile();
    });
    return { context, pin, editor: e, writingMode:context.mode==="file" ? writingMode : undefined };
  }
  async function afterSend(s: Send, turn?: Turn, proposal?: WorkingEdit) {
    if (s.context?.mode !== "working") setIntent(null);
    if (turn?.status !== "completed" || !s.context) return;
    if (s.context.mode === "compose") {
      if (s.layoutPin) rememberLayout({turn:turn.id,handle:s.layoutPin});
      if (!s.context.writing || !("template" in s.context.writing)) mark(turn.id);
      return;
    }
    if (s.context.mode==="working") {
      if (proposal?.turn===turn.id && e && s.editor===e && !e.closed) {
        const doc=s.context;
        reveal();
        await work(()=>e.proposeWorking(doc,proposal));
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
    reveal();
    await work(() => e.propose(s.pin!, turn.answer));
  }
  return {
    enabled: available,
    editor: e,
    visible: available && visible,
    show,
    chooser, pickSkill, canPick, chooseMode, off, accepted,
    shelf:{current:templates,error:templateError,busy:starting || !!e?.working,refresh:reloadTemplates,
      layoutSource,
      open:(file:TemplateFile,turn?:Turn)=>void open({id:file.id,name:file.name,template:file,from:turn})},
    writing, missingFile, writingFiles:o.writingFiles, auth:o.auth, saveMarkdown:o.download,
    refreshFiles:o.refresh,
    choose,
    links, desk, resume:(item:DeskItem)=>open({id:item.source ?? item.slot,name:item.name,resume:item}),
    docs: o.docs.filter((d) => isFile(d.name)),
    compose,
    open,
    departure,
    attach,
    work,
    approve,
    toggle: () => {
      if (visible) return show(false);
      o.prepare(true);
      show(true);
      choose(false);
    },
    beforeSend,
    afterSend,
    composed,
    turn:(id:string)=> o.chat?.turns.find(t=>t.id===id),
    capture,
    linkFile,
    linkScope, range, setRange, source:o.source,
    save,
    download, withSummary, weeklyTurn,
    unpin,
    intent,
    attached,
    needsGrant,
    current,
    blocked: starting || !!e?.working || !!e?.review || !!e?.operation,
    starting,
    changeMode: (mode: Pin["mode"]) => {
      if (pin && e) {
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
type Control = ReturnType<typeof useDocuments>;

export function DocumentActions({ turn, docs: d, disabled }: { turn: Turn; docs: Control; disabled: boolean }) {
  const saved = d.links.filter((l) => l.turn === turn.id)[0];
  const active = d.editor?.sourceTurn === turn.id || !!(saved && saved.id === d.editor?.source);
  // Use the delivered style for this document only. Keep the original auto
  // choice on retry and leave partial edits and mixed methods in plain chat.
  const staged = turn.receipts?.some(r=>r.operation==="policy_format" && r.result==="completed");
  const report = __ONEDIT_REPORT__ && turn.receipts?.some(r => r.presentation === REPORT_STYLE || staged || weeklyParts(turn)?.length ||
    (r.documentMode === "compose" && r.writingSkill?.selection === "auto" &&
     r.writingSkill.style === "public-report" && r.writingSkill.delivery !== "revision"));
  const writing = turn.receipts?.find(r=>r.writingSkill)?.writingSkill;
  const methods = turn.receipts?.flatMap(r=>r.writingSkills || (r.writingSkill?.version ? [r.writingSkill] : [])) || [];
  const missing = turn.receipts?.some(r=>r.writingUnavailable);
  const press = writing?.key==="press-release" && writing.delivery!=="revision";
  const templates = d.shelf.current.filter(f=>methods.some(m=>m.delivery!=="revision" && m.key===f.method));
  function draft() {
    const paper=pressDraft(turn);
    const choice=d.shelf.layoutSource;
    const file=choice?.turn===turn.id && templates.find(t=>t.handle===choice.handle);
    if(file && file.layout) {
      paper.layout=file.layout;
      paper.reference=file.handle;
    }
    return paper;
  }
  const usage = (missing || !!methods.length) && <details className="writing-use">
    <summary>{methods.length ? "작성법 참고 · "+methods.map(m=>m.delivery==="revision"?"부분 수정":m.title).join(" · ") : "작성법 확인 불가"}</summary>
    {methods.map(m=><p key={m.key}>{m.delivery==="revision" ? "자동 조회 · 부분 수정 공통 원칙만" :
      <>{m.selection==="auto"?"자동 조회":"직접 지정"} · {m.title} v{m.version} · {m.styleTitle}</>}</p>)}
    {missing && <p>일부 작성법을 확인할 수 없어 적용하지 못했습니다.</p>}
    {weeklyParts(turn) && <p>요약을 검토한 뒤 한글 문서에서 요약 저장·취합을 누르면 제출본이 두 번째 쪽부터 이어집니다.</p>}
    {staged && <p>초안을 작성한 뒤 같은 모델로 구성과 서식을 정리했습니다.</p>}
    {methods.length>0 && <p>이번 응답에 전달된 작성법입니다. 다음 요청에는 자동으로 다시 판단합니다.</p>}
    <button className="to-document" disabled={disabled || !d.canPick} onClick={d.pickSkill}>다음 요청의 작성법 선택</button>
  </details>;
  if (writing?.kind==="draft") return <SkillDraft key={turn.id} turn={turn} disabled={disabled} download={d.saveMarkdown}
    auth={d.auth} home={d.writingFiles.home} refresh={d.refreshFiles}/>;
  const pending=d.desk.find(item=>item.version && item.turn===turn.id);
  const card = !!pending || !!saved || active || d.composed === turn.id || report || !!writing && writing.selection!=="auto";
  const copies = templates.map(f=><button key={f.handle} className="to-document template-open" disabled={disabled}
    onClick={()=>d.shelf.open(f,turn)}>사본 열기 · {f.name} v{f.version}</button>);
  const format = !active && <>
    {press && <button className="to-document press-open" disabled={disabled} onClick={()=>void d.open({...turn,press:draft()})}>
      <Icon name="file" size={16}/>보도자료 서식</button>}
    {copies.length>1 ? <details className="template-picker">
      <summary>저장된 문서 사본 열기 · {copies.length}개</summary>
      {copies}
    </details> : copies}
  </>;
  if (!card)
    return (
      <>
      <button
        className="to-document"
        disabled={disabled}
        title="이 답변으로 한글 문서 미리보기"
        onClick={() => void d.open(turn)}
      >
        <Icon name="file" size={16} />
        한글 문서로 열기
      </button>
      {format}{usage}</>
    );
  return (
    <>
    <button
      className="doc-card"
      disabled={disabled}
      onClick={() => (active ? d.show(true) : pending ? void d.resume(pending) : void d.open(saved || (report ? {...turn,report:reportPreview(turn)} : turn)))}
    >
      <span className="doc-icon">
        <Icon name="file" size={21} />
      </span>
      <span>
        <b>{pending?.name || saved?.name || title(turn)}</b>
        <small>
          {active ? "편집 중인 문서" : pending ? "임시본 이어서 편집" : saved ? "한글 문서 · v" + saved.version :
            [writing?.title || (writing ? "작성 스킬" : ""), report ? "공공보고서 미리보기" : "한글 문서 미리보기"].filter(Boolean).join(" · ")}
        </small>
      </span>
      <Icon name="external" size={17} />
    </button>
    {format}{usage}</>
  );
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
  if (!d.attached) return null;
  return (
    <div className="doc-selection">
      <div>
        {pin ? <>
          <div className="selection-mode" role="group" aria-label="선택한 글 사용 방법">
            <button disabled={disabled} aria-pressed={pin.mode==="edit"} onClick={() => d.changeMode("edit")}>
              <Icon name="pen" size={14}/>수정
            </button>
            <button disabled={disabled} aria-pressed={pin.mode==="ask"} onClick={() => d.changeMode("ask")}>
              <Icon name="chat" size={14}/>질문
            </button>
          </div>
          <small title="앞뒤 문맥은 최대 120자씩 자동으로 참고하며, 수정은 선택한 글에만 적용됩니다.">
            {[...pin.read.text].length.toLocaleString()}자 선택
          </small>
        </> : <>
          <Icon name="file" size={16} />
          <strong>{d.writing ? d.writing.title : d.intent === "report" ? "공공보고서 작성" : d.intent === "working" ? "작업본 연결 · "+d.editor?.name :
            d.intent === "form" ? "서식 채우기 · "+d.editor?.name : d.intent === "file" ? "현재 저장본 참조" : "한글 문서 작성"}</strong>
        </>}
        <button className="icon-btn" disabled={disabled} aria-label="문서 연결 해제" onClick={d.unpin}>
          <Icon name="cross" size={16} />
        </button>
      </div>
      {d.writing ? <p role={d.missingFile ? "alert" : undefined}>
        {d.missingFile ? (d.writing.weekly?"제출본 목록이 달라졌습니다. 주간업무보고 취합에서 파일과 순서를 다시 확인하세요.":"선택한 첨부가 빠졌습니다. 작성 스킬을 다시 선택하거나 연결을 해제하세요.") : d.writing.hint}
      </p> : d.intent==="working" ? <details className="working-scope">
        <summary>본문·표 {d.range}번부터 · 최신 목록과 필요한 원문 참조</summary>
        <label className="form-range">시작 문단
          <input aria-label="참조 범위" value={d.range} onChange={ev=>d.setRange(ev.target.value)} disabled={disabled}/>
          <small>본문,표 순서 · 예시 1,65</small>
        </label>
        <p>연결 중에는 매번 본문과 표 안 문단을 각각 최대 64개까지 확인합니다. 한 번에 한 문단만 미리보기 승인 후 수정합니다.</p>
      </details> : d.intent==="form" ? <>
        <label className="form-range">작성 구역
          <input aria-label="작성 구역" value={d.range} onChange={ev=>d.setRange(ev.target.value)} disabled={disabled}/>
          <small>여러 구역 1,2 · 일부 블록 1:3-8</small>
        </label>
        <p>구역 번호만 쓰면 해당 구역 전체를 모델이 읽습니다. 다른 첨부는 참고자료로만 사용합니다.</p>
      </> : <p>
        {pin?.read.text ??
          (d.intent === "file" ? d.current?.name : d.intent === "report" ? "문단별 두 줄 기준을 온편집 미리보기에서 확인합니다." : "원하는 내용을 설명하면 문서 초안을 작성합니다.")}
      </p>}
      {d.needsGrant && (
        <button className="grant" onClick={settings}>
          사용이 차단된 파일입니다. 자료 설정 열기
        </button>
      )}
    </div>
  );
}

function DocumentChooser({ d, inline=false }: { d: Control; inline?:boolean }) {
  const [skills, showSkills] = useState(false);
  const e = d.editor;
  const choices = [...d.links, ...d.docs.filter((f) => !d.links.some((link) => link.id === f.id))];
  if (skills || d.chooser==="skill" || d.chooser==="weekly") return <SkillLibrary auth={d.auth} pick={d.compose} files={d.writingFiles}
    weekly={d.chooser==="weekly"} download={d.saveMarkdown} open={(id,name)=>void d.open({id,name})}
    back={skills?()=>showSkills(false):undefined} close={()=>{showSkills(false);d.choose(false);}}
    mode={d.writing ? "manual" : d.off ? "off" : "auto"} chooseMode={d.chooseMode}/>;
  const content=(
      <div className="panel-body">
        {e?.name && (
          <button
            className="doc-line"
            onClick={() => {
              d.choose(false);
              d.show(true);
            }}
          >
            <Icon name="pen" />
            <span>
              <b>{e.name}</b>
              <small>{e.unsaved ? "저장하지 않은 변경 있음" : "현재 편집 문서"}</small>
            </span>
          </button>
        )}
        {!e?.name && d.desk.map((item,i)=><button key={item.slot} className="doc-line resume-edit"
          onClick={()=>void d.resume(item)}>
          <Icon name="pen"/>
          <span><b>{item.version ? "임시본 이어서 편집" : "마지막 문서 열기"}</b>
          <small>{item.name} · {item.edition?"v"+item.edition+" · ":""}{new Date(item.touched).toLocaleString("ko-KR")}
            {i===0 && item.version ? " · 정식 저장 전" : ""}</small></span>
        </button>)}
        <button className="doc-line new-doc" onClick={()=>d.compose()}>
          <Icon name="compose" />
          <span>
            <b>대화로 문서 작성</b>
            <small>갈피가 작성한 답변을 검토하고 새 문서로 엽니다.</small>
          </span>
        </button>
        {__ONEDIT_REPORT__ && <button className="doc-line new-report" onClick={()=>d.compose("report")}>
          <Icon name="file" />
          <span><b>공공보고서 작성</b>
            <small>명사종결형 개조식과 표로 작성하고, 15pt 본문이 두 줄에 맞는지 확인합니다.</small>
          </span>
        </button>}
        <button className="doc-line writing-open" disabled={!d.canPick} onClick={()=>showSkills(true)}>
          <Icon name="book" />
          <span><b>작성 스킬</b><small>문서에 맞는 작성법을 고르거나 부서별 주간업무보고를 합칩니다.</small></span>
          <Icon name="arrow" size={16}/>
        </button>
        <h3>내 자료에서 열기</h3>
        {choices.length === 0 && <p>대화창에 HWP 또는 HWPX 파일을 첨부해 주세요.</p>}
        {choices.map((f) => (
          <button className="doc-line" key={f.id} onClick={() => void d.open(f)}>
            <Icon name="file" />
            <span>
              <b>{f.name}</b>
              <small>
                v{f.version}
                {"turn" in f ? " · 이 대화에 저장됨" : ""}
              </small>
            </span>
            <Icon name="external" size={16} />
          </button>
        ))}
      </div>
  );
  if(inline)return <aside className="onedit-pane editor-launch doc-library" aria-label="온편집">
    <header className="panel-head"><h2><Icon name="editor"/>온편집</h2>
      <button aria-label="편집창 접기" className="icon-btn" onClick={()=>d.show(false)}><Icon name="cross"/></button>
    </header>
    {content}
  </aside>;
  return <Modal title="한글 문서" close={()=>d.choose(false)} variant="doc-library">{content}</Modal>;
}
function Review({ d, e }: { d: Control; e: Editor }) {
  const r = e.review!;
  if(r.kind==="form")return <FormReview key={r.turn} item={r} editor={e}
      approve={d.approve} run={d.work} source={d.source}/>;
  const edit = r.kind === "edit";
  const cancel = () => {
    if (!e.working) void d.work(() => e.cancel());
  };
  if (r.kind==="reportDraft") return <ReportEditor key={r.report.id} report={r.report} focus={r.focus} d={d} e={e} close={cancel}/>;
  if (r.kind==="pressDraft") return <PressEditor key={r.turn} draft={r.press} templates={d.shelf.current} close={cancel} busy={e.working} error={e.invalid} mergeRejected={r.mergeRejected}
    preview={press=>void d.work(()=>e.prepare({id:r.turn,answer:r.answer,press}))}/>;
  const report = r.kind==="create" ? r.report : undefined;
  const press = r.kind==="create" ? r.press : undefined;
  const source = r.kind==="create" ? d.turn(r.turn) : undefined;
  const fit = report && r.kind==="create" ? reportFit(r.prepared,report.markdown) : null;
  const weekly=weeklyParts(source);
  const excerpts=weeklyProof(source)?.initialExcerpts;
  const page = report && r.kind==="create" ? onePageReview(report,r.prepared.layout,e.canFitPage) : null;
  const tooLong = !!weekly && r.kind==="create" && (r.prepared.layout.pageCount!==1 || page?.ok===false);
  const blocked = tooLong || page?.ok===false || (!!fit && (!fit.valid || !!fit.issues.length)) ||
    (!!(fit || press) && r.kind==="create" && r.prepared.layout.overflow !== false);
  return (
    <Modal
      title={edit ? "선택한 부분 수정" : r.kind === "open" ? (r.plan.recovered?"임시본 복원 확인":r.plan.template?"서식 사본 열기":"원본 열기 확인") : press ? "보도자료 미리보기" : report ? "공공보고서 미리보기" : "새 한글 문서 미리보기"}
      close={cancel}
      variant="doc-review"
    >
      <div className="panel-body">
        {r.kind === "create" && (
          <>
            <div className="doc-meta">
              <b>{r.prepared.layout.pageCount}쪽</b>
              {report && !weekly && e.canFitPage && (report.onePage || r.prepared.layout.pageCount>1) &&
                <button className="report-action" disabled={e.working} onClick={()=>void d.work(()=>e.togglePageFit(report))}>
                  {report.onePage ? "원래 줄 간격으로 다시 보기" : "한 쪽 맞춤(줄 간격만)"}
                </button>}
              {source && !report && !press && <button className="report-action" disabled={e.working}
                onClick={()=>void d.work(()=>e.prepare({...source,press:pressDraft(source)}))}>보도자료 서식</button>}
              {press && source ? <><span>{layouts[press.layout]}</span><button className="report-action" disabled={e.working}
                 onClick={()=>void d.work(()=>e.prepare({...source,press}))}>서식·본문 수정</button></> :
                fit && report ? <button className="report-action" disabled={e.working} onClick={()=>void d.work(()=>e.editReport(report,fit.issues[0]?.text))}>본문 수정</button> :
                source && __ONEDIT_REPORT__ ? <button className="report-action" disabled={e.working} onClick={()=>void d.work(()=>e.prepare({...source,report:reportPreview(source)}))}>공공보고서로 보기</button> :
                  <span>HWPX · 새 문서</span>}
            </div>
            {page && <div className={"report-page-fit"+(page.ok ? "" : " attention")} role="status">
              <b>{page.title}</b><span>{page.note}</span>
            </div>}
            {excerpts?.length ? <p className="doc-warning">제출 순서 {excerpts.join(", ")}번은 첫 모델 입력에 원문 전체가 들어가지 않았습니다. 요약에 필요한 일정이 빠지지 않았는지 확인하세요. 취합본에는 원본이 전부 들어갑니다.</p> : null}
            {weekly && <p className={tooLong ? "doc-warning" : "doc-notes"}>{tooLong ?
              "첫 장 요약은 한 쪽이어야 합니다. ‘본문 수정’에서 요약만 고친 뒤 다시 미리 보세요. 제출본은 그대로 둡니다." :
              "요약을 검토한 뒤 문서를 열어 ‘요약 저장·취합’을 누르세요. 원본 "+weekly.length+"개는 두 번째 쪽부터 그대로 붙습니다."}</p>}
            {press && <p className={blocked ? "doc-warning" : "doc-notes"}>{blocked ? "조판 범위를 확인할 수 없습니다. 수정한 뒤 다시 미리 보세요." :
              (press.simpleTables?"세로 병합 없이 일반 표로 작성합니다. ":"")+"보도자료의 표 배치를 사용합니다. 글꼴과 셀 너비는 온편집 기본값이며 기관 로고는 복사하지 않습니다."}</p>}
            {report && fit && <>
              <div className={"report-fit"+(!fit.valid || fit.issues.length || r.prepared.layout.overflow!==false ? " attention":"")} role="status">
                <strong>{fit.missing ? "원문과 문단 기호가 다릅니다" : !fit.valid || r.prepared.layout.overflow == null ? "조판을 확인할 수 없습니다" : r.prepared.layout.overflow ? "본문이 영역을 벗어납니다" :
                  fit.issues.length ? `수정할 항목 ${fit.issues.length}개` : fit.bullets.length ? `불릿 ${fit.bullets.length}개 모두 두 줄 이내` : "확인할 불릿이 없습니다"}</strong>
                <span>온편집 조판 · 표 제외</span>
              </div>
              {(!fit.valid || !!fit.issues.length || r.prepared.layout.overflow!==false) && <p className="doc-warning">{fit.missing ? "대제목·목록 기호와 번호를 확인하고 다시 미리 보세요." :
                fit.issues.some(x=>x.count && x.count>2) ? "표시한 항목을 직접 줄이거나 의미에 따라 나눈 뒤 다시 미리 보세요." :
                "본문과 표의 배치를 확인하고 다시 미리 보세요."}</p>}
              {fit.runs.map(run=><p key={run.index} className="doc-warning">
                {run.page ? run.page+"쪽 · " : ""}‘{run.label}’부터 {run.mark} 항목이 {run.length}개 연속됩니다.
                같은 논점에 속하는 항목은 묶을 수 있습니다. 내용상 필요하면 그대로 두세요.
              </p>)}
              <ReportNotes report={report}/>
            </>}
            {r.quoteParagraphs>0 && <div className="doc-meta" role="status">인용 문단 {r.quoteParagraphs}개를 일반 문단으로 표시합니다.</div>}
            <div className={"draft-paper" + (r.hasTitle ? " has-title" : "")}>
              {r.prepared.blocks.map((b, i) =>
                b.kind === "paragraph" ? (
                  <p key={i} className={fit?.issues.some(x=>x.index===i) ? "report-long" :
                      report && i>0 && /^[IVXLCDM]+\.\s/.test(b.text.trim()) ? "report-chapter" :
                      report && /^\s*□/.test(b.text) ? "report-task" : undefined}>
                    {b.text}
                    {report && fit?.issues.filter(x=>x.index===i).map(x=><button className="report-count" key={i} disabled={e.working}
                      onClick={()=>void d.work(()=>e.editReport(report,x.text))}>{x.page?`${x.page}쪽 · `:""}{x.count?`${x.count}줄`:"줄 수 미확인"} 수정</button>)}
                  </p>
                ) : "rows" in b ? (
                  <div className="table-view" key={i}>
                    <table>
                      <tbody>
                        {b.rows.map((cells, j) => (
                          <tr key={j}>
                            {cells.map((cell, k) => (
                              <td key={k}>{cell}</td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <div className="table-view" key={i}><table><tbody>
                    {cellsFor(b.grid).map((row,j)=><tr key={j}>{row.map(c=>
                      <td key={c.col} rowSpan={c.rowSpan} colSpan={c.colSpan}>{c.text}</td>)}</tr>)}
                  </tbody></table></div>
                ),
              )}
            </div>
            <div className="doc-notes">
              {r.literalRules>0 && <small>온편집에서 지원하지 않는 가로 구분선 {r.literalRules}개를 원문 기호 그대로 표시했습니다. 적용 전 위치를 확인하세요.</small>}
              <small>온편집에서 조판한 내용입니다. 글꼴과 줄바꿈은 사용 환경에 따라 달라질 수 있습니다.</small>
              {[...new Set(r.prepared.warnings)].map((w) => (
                <small key={w}>{notes[w] || w}</small>
              ))}
            </div>
          </>
        )}
        {r.kind === "open" && (
          <>
            <b className="open-name">{r.plan.file.fileName}</b>
            <p>
              {r.plan.recovered ? "임시본" : "v"+d.docs.find((f) => f.id === r.plan.file.destination.hostVersion)?.version} ·{" "}
              {r.plan.file.format.toUpperCase()} · {r.plan.file.byteLength.toLocaleString()}바이트
            </p>
            {r.plan.recovered ? <p>저장본을 바꾸지 않고 마지막 임시본을 엽니다. 원래 기기의 실행 취소 기록은 옮겨지지 않습니다.</p> :
              r.plan.template ? <p>등록한 HWPX의 내용을 그대로 복사합니다. 이전 문구가 남아 있는지 확인하세요.
              {r.turn && " 대화의 작성안은 왼쪽에 유지됩니다."} 처음 저장하면 원본과 분리됩니다.</p> : <p>
              온편집이 원본을 검사한 후 편집용 사본으로 엽니다.{" "}
              {r.plan.file.format === "hwp"
                ? "HWP 원본은 보존하고 HWPX로 저장합니다."
                : "저장할 때 새 판본을 추가합니다."}
            </p>}
          </>
        )}
        {r.kind === "edit" && (
          <>
            <div className="doc-meta">
              <span>{r.place ?? "선택한 부분만 변경"}</span>
              <span>
                {r.proposal.layout.beforePages}쪽 → {r.proposal.layout.afterPages}쪽
              </span>
            </div>
            <div className="edit-compare">
              <h3>수정 전</h3>
              <p>{r.proposal.before}</p>
            </div>
            <div className="edit-compare after">
              <h3>수정 후</h3>
              <p>{r.proposal.after}</p>
            </div>
            {r.proposal.layout.overflow && <p className="doc-warning">내용이 영역을 벗어날 수 있습니다.</p>}
          </>
        )}
        {!edit && e.name && (
          <p>현재 편집기를 새 문서로 전환합니다. 저장된 이전 판본은 내 자료에 그대로 남습니다.</p>
        )}
        {e.invalid && (
          <div className="doc-warning" role="alert">
            {e.invalid}
          </div>
        )}
      </div>
      <div className="doc-foot">
        <button className="secondary" disabled={e.working} onClick={cancel}>
          취소
        </button>
        <button className="primary" disabled={e.working || blocked} onClick={() => void d.approve()}>
          {edit ? "선택 부분에 적용" : r.kind === "open" ? (r.plan.recovered?"승인하고 복원":"승인하고 열기") : "승인하고 새 문서 열기"}
        </button>
      </div>
    </Modal>
  );
}
function Find({ d, e }: { d: Control; e: Editor }) {
  const w = e.window!;
  const find = (kind: "body" | "cell", start = 1) => void d.work(() => e.find(kind, start));
  return (
    <Modal title="수정할 문단 선택" close={d.hideTargets} variant="doc-library">
      <div className="panel-body">
        <p>
          제목과 빈 문단도 순서에 포함됩니다. 원하는 문단을 직접 확인해 주세요. 일부 글자만 바꾸려면 편집기에서
          선택하세요.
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
        {w.entries.map((t) => (
          <button
            key={t.ordinal}
            className="doc-line"
            disabled={e.working || !t.supported}
            onClick={() => {
              if (t.supported) d.capture(t.id);
            }}
          >
            <span>
              <small>
                문단 {t.ordinal}
                {t.page ? " · " + t.page + "쪽" : ""}
                {t.cell ? " · " + t.cell.row + "행 " + t.cell.column + "열" : ""}
              </small>
              {t.supported ? t.text : "비어 있거나 지원되지 않는 문단"}
            </span>
          </button>
        ))}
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
          onClick={() => find(w.kind, w.start - 8)}
        >
          이전
        </button>
        <button className="secondary" disabled={e.working || !w.more} onClick={() => find(w.kind, w.start + 8)}>
          다음
        </button>
      </div>
    </Modal>
  );
}

function WorkPanel({ d, e, busy }: { d: Control; e: Editor; busy: boolean }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // A click inside the separate editor frame doesn't bubble to the host.
    const dismiss = () => menu.current?.hidePopover();
    if (!d.visible) dismiss();
    window.addEventListener("blur", dismiss);
    return () => window.removeEventListener("blur", dismiss);
  }, [d.visible]);
  useEffect(() => {
    if (frame.current) d.attach(frame.current);
  }, [e]);
  const locked = d.blocked || busy || !e.connected || !e.name || e.recoveryRequired;
  const tools = e.caps?.methods;
  const state = e.state;
  const selected = state?.hasSelection && !state.composition && !e.operation && !e.pendingSave &&
    (!e.pin || e.pin.snapshot.selectionRevision !== state.selectionRevision);
  const weekly = d.weeklyTurn;
  const notice = e.working ? "문서를 확인하고 있습니다." : e.message;
  return (
    <>
      <aside
        className={"onedit-pane" + (d.visible ? "" : " tucked")}
        aria-label="한글 문서 편집기"
        aria-hidden={!d.visible}
        inert={!d.visible}
      >
        <div className="frame-stage">
          <iframe
            title="온편집"
            ref={frame}
            referrerPolicy="no-referrer"
            sandbox="allow-scripts allow-same-origin"
            allow="clipboard-read 'none'; clipboard-write 'none'"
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
                <button className="secondary" onClick={() => d.choose(true)}>
                  내 자료에서 열기
                </button>
              )}
            </div>
          )}
        </div>
        <div className={"editor-status" + (e.invalid ? " warn" : "")}>
          <button className="mobile-back" aria-label="대화로 돌아가기" onClick={() => d.show(false)}>
            <Icon name="chat" size={16} />대화
          </button>
          {weekly && !selected && !e.pin && d.intent!=="working" && (
            <button className="use-selection" disabled={locked || state?.readonly || !!e.pendingSave}
              onClick={()=>void d.withSummary()} title="첫 장 요약을 저장하고 부서별 원본을 붙여 내려받습니다">
              <Icon name="download" size={15}/>{!e.unsaved && e.source?"요약 포함 취합":"요약 저장·취합"}
            </button>
          )}
          {!selected && e.canLink && d.intent!=="working" && !e.pin && (
            <button className={"use-selection"+(weekly ? " weekly-work" : "")}
              aria-label="작업본과 대화" title="작업본과 대화" disabled={locked || state?.readonly || !!e.pendingSave}
              onClick={()=>d.linkScope("working")}><Icon name="chat" size={15}/>작업본과 대화</button>
          )}
          {selected && (
            <button className="use-selection" disabled={locked}
              onPointerDown={(ev) => ev.preventDefault()} onClick={() => d.capture()}>
              <Icon name="quote" size={15} />선택한 글로 대화
            </button>
          )}
          <span role={e.invalid || e.draftIssue ? "alert" : "status"}>
            {e.invalid || <>
              {e.draftLabel && <small className="checkpoint-note">{e.draftLabel} </small>}
              {!e.draftIssue && (notice || (!selected && !e.pin && "글을 선택하면 갈피에서 수정하거나 질문할 수 있습니다."))}
            </>}
          </span>
          {e.operation && !e.working && (
            <button className="secondary" onClick={() => void d.work(() => e.recover())}>
              적용 결과 확인
            </button>
          )}
          <button
            className="primary"
            disabled={
              locked || (!e.pendingSave && !e.unsaved && !!e.source && !state?.source?.conversionRequired)
            }
            onClick={() => void d.save()}
          >
            {e.pendingSave && !e.working ? "저장 확인" : "저장"}
          </button>
          <button className="icon-btn" aria-label="문서 작업" title="문서 작업" popoverTarget="editor-menu">
            <svg aria-hidden="true" width="20" height="20" viewBox="0 0 20 20" fill="currentColor">
              <circle cx="4" cy="10" r="1.6" /><circle cx="10" cy="10" r="1.6" /><circle cx="16" cy="10" r="1.6" />
            </svg>
          </button>
          <div id="editor-menu" popover="auto" ref={menu} role="group" aria-label="문서 작업"
            onClick={(ev) => {
              if ((ev.target as Element).closest("button:enabled")) ev.currentTarget.hidePopover();
            }}>
            {e.canFillForm && <button disabled={locked || state?.readonly || !!e.pendingSave} onClick={()=>d.linkScope("form")}>
              <Icon name="pen" size={16}/>서식 채우기
            </button>}
            {tools?.includes("listTargets") && tools.includes("pinTarget") && (
              <button disabled={locked} onClick={() => void d.work(() => e.find("body", 1))}>
                <Icon name="search" size={16} />문단 찾기
              </button>
            )}
            <button
              title="최신 판본을 저장한 뒤 질문에 참조"
              disabled={locked || e.unsaved || !e.source || state?.source?.conversionRequired}
              onClick={d.linkFile}
            >
              <Icon name="file" size={16} />저장본 참조
            </button>
            <button disabled={locked || !state?.canUndo} onClick={() => void d.work(() => e.history("undo"))}>
              <Icon name="undo" size={16} />실행 취소
            </button>
            <button disabled={locked || !state?.canRedo} onClick={() => void d.work(() => e.history("redo"))}>
              <Icon name="redo" size={16} />다시 실행
            </button>
            <button disabled={locked} onClick={() => void d.download()}>
              <Icon name="download" size={16} />HWPX 다운로드
            </button>
            <button disabled={e.working || busy} onClick={d.departure}>
              <Icon name="cross" size={16} />문서 닫기
            </button>
          </div>
          <button aria-label="편집창 접기" title="편집창 접기" className="icon-btn tuck" onClick={() => d.show(false)}>
            <Icon name="panel" />
          </button>
        </div>
      </aside>
      {e.review && <Review d={d} e={e} />}
      {e.window && !e.review && <Find d={d} e={e} />}
    </>
  );
}
export function Documents({ d, busy }: { d: Control; busy: boolean }) {
  if (!d.enabled) return null;
  return (
    <>
      {d.chooser && <DocumentChooser d={d} />}
      {d.visible && !d.editor && !d.chooser && <DocumentChooser d={d} inline/>}
      {d.editor && <WorkPanel key={d.editor.session.sessionId} e={d.editor} d={d} busy={busy} />}
    </>
  );
}

function ReportNotes({report}:{report:Report}) {
  return <details className="report-notes">
    <summary>채팅 원문과 분리 내역 · {report.detached.length}건 분리{report.uncertain.length ? ` · ${report.uncertain.length}건 확인` : ""}</summary>
    {report.detached.length>0 && <p>처음 본문에서 분리한 출처 표기와 작성 메모<br/>{report.detached.join(" · ")}</p>}
    {report.uncertain.length>0 && <p>처음 변환할 때 업무 코드나 본문일 수 있어 남겨 둔 표기입니다. 제출 문서와 무관한 경우 본문 수정에서 지워 주세요.<br/>{report.uncertain.join(" · ")}</p>}
    <p>저장되는 본문은 아래 미리보기와 같습니다. 원래 답변과 자료는 채팅에서 확인할 수 있습니다.</p>
    <pre>{report.answer}</pre>
  </details>;
}
function ReportEditor({report,focus,d,e,close}:{report:Report;focus?:string;d:Control;e:Editor;close:()=>void}) {
  const [text,change]=useState(report.markdown);
  const issue=reportProblem(text);
  const editor=useRef<HTMLTextAreaElement>(null);
  useEffect(()=>{
    const area=editor.current;
    if (!focus || !area) return;
    // Focus a single exact paragraph. Never guess among similar or repeated lines.
    const plain=(v:string)=>v.trim().replace(/\*\*/g,"").replace(/\s+/g," ");
    const matches=[...area.value.matchAll(/[^\n]+/g)].filter(x=>plain(x[0])===plain(focus));
    if (matches.length!==1) return;
    const start=matches[0].index!;
    area.focus();
    area.setSelectionRange(start,start+matches[0][0].length);
  },[focus]);
  return <Modal title="공공보고서 본문 수정" close={close} variant="doc-review">
    <div className="panel-body">
      <p className="report-help">첫 줄은 ## 제목, 본문은 □·○·-·※ 순으로 필요한 단계만 씁니다. 항목 끝은 ‘지원 예정’, ‘검토 중’처럼 실제 상태를 살린 명사형으로 씁니다. 채팅 원문은 그대로 유지됩니다.</p>
      <textarea ref={editor} className="report-editor" aria-label="제출용 GFM 본문" value={text}
        readOnly={e.working} onChange={ev=>change(ev.target.value)} spellCheck={false}/>
      {(issue || e.invalid) && <p role="alert" className="doc-warning">{issue || e.invalid}</p>}
      <ReportNotes report={report}/>
    </div>
    <div className="doc-foot">
      <button className="secondary" disabled={e.working} onClick={close}>취소</button>
      <button className="primary" disabled={e.working || !!issue}
        onClick={()=>void d.work(()=>e.prepare({id:report.id,answer:report.answer,report:{...report,markdown:text.trim()}}))}>다시 미리보기</button>
    </div>
  </Modal>;
}
