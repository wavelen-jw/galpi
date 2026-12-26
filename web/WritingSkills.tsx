import {useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type RefObject} from "react";
import {createPortal} from "react-dom";
import type {Doc,Turn} from "./chatTypes";
import {explain, hostApi, type HostAccess, type WritingSpec} from "./onedit";
import {Icon, Modal, type SymbolName} from "./ui";
import {DraftSetup, PersonalSkill, savePrivate, SkillFields, skillChoice, validFields,
  type PersonalCatalog, type PersonalSummary} from "./PersonalSkills";
import {WeeklyCompilation} from "./WeeklyCompilation";

type Method = {key:string; sha256:string; title:string; description:string; inputs:string; method:string;
  styleTitle?:string; principles?:string; shared?:string;version?:number;operation?:string};
export type WritingChoice = {spec:WritingSpec; title:string; hint:string; files:string[]; weekly?:boolean; fromLibrary?:string; layoutPin?:string};
export type WeeklySession = {order:string[]; skipped:string[]; review?:import("./WeeklyCompilation").Review; output?:File};
export type WritingFiles = {
  spaces?:import("./workspace").Space[]; library:Doc[]; permit:(id:string, enabled:boolean)=>Promise<void>; hasConversation:boolean; prepareDraft:(ids:string[],text:string)=>boolean;
  weekly: {current: WeeklySession | undefined};
  saved:Doc[]; home:string;
  prepareSummary:(ids:string[],tableOnly?:boolean)=>boolean; originals:Doc[]; workspace:string; keep:(file:File)=>Promise<string>;
  files:Doc[]; pending:boolean;
};
type Pick = (choice:WritingChoice)=>void;
// Short navigation copy. Details, prerequisites and the binding hash come
// from the same reviewed catalog used to construct the model request.
const summary:Record<string,{icon:SymbolName;purpose:string;short:string}> = {
  "policy-report":{icon:"report",short:"문제와 과제, 추진일정",purpose:"문제와 원인을 짚고 추진방향, 핵심 과제, 실행 일정으로 연결합니다."},
  "press-release":{icon:"file",short:"독자가 체감할 변화",purpose:"독자가 체감할 변화와 효과를 제목과 첫 문단에 담습니다."},
  "speaking-notes":{icon:"quote",short:"행사 발언과 인사말",purpose:"화자와 청중, 발언 시간에 맞춰 낭독 원고나 현장용 요지를 씁니다."},
  "event-plan":{icon:"clock",short:"진행 순서와 역할",purpose:"행사 목적, 진행 순서, 시간과 담당자별 역할을 정리합니다."},
  "weekly-compilation":{icon:"copy",short:"여러 HWPX 합치기",purpose:"부서별 HWPX 원본을 순서대로 합칩니다. 첫 쪽 요약은 선택 사항입니다."},
};

type Entry = Method | PersonalSummary;
function choice(m:Entry):WritingChoice {
  if ("owned" in m) return skillChoice(m);
  return {spec:{key:m.key,sha256:m.sha256},title:"작성 스킬 · "+m.title,files:[],hint:m.inputs};
}
function useCatalog(auth?:HostAccess) {
  const [methods,setMethods] = useState<Method[]>();
  const [personal,setPersonal] = useState<PersonalCatalog>();
  const [error,issue] = useState("");
  const [personalError,warn] = useState("");
  const [revision,refresh]=useState(0);
  useEffect(()=>{
    let alive=true;
    setMethods(undefined);setPersonal(undefined);
    issue("");warn("");
    if (auth) {
      hostApi<Method[]>(auth,"writing-skills",{}).then(list=>{if(alive)setMethods(list);})
        .catch(err=>{if(alive)issue(explain(err));});
      hostApi<PersonalCatalog>(auth,"personal-list",{}).then(list=>{if(alive)setPersonal(list);})
        .catch(err=>{if(alive)warn(explain(err));});
    }
    return ()=>{alive=false;};
  },[auth,revision]);
  return {methods,error,personal,personalError,reload:()=>refresh(r=>r+1)};
}

function group(m:Entry) {
  return "owned" in m ? m.owned?"내 스킬":"공유 스킬" : m.operation==="compile-hwpx"?"파일 취합":"문서 작성";
}

// Only interpret a leading command while the user is editing it. Selecting a
// skill never sends a message and never inserts its instructions into the text.
export function useSkillShortcuts(field:RefObject<HTMLTextAreaElement|null>, auth:HostAccess|undefined,
    text:string, change:(v:string)=>void, pick:Pick, weekly:()=>void) {
  const id=useId();
  const box=useRef<HTMLDivElement>(null);
  const [active,toggle]=useState(false);
  const [index,highlight]=useState(0);
  const command=active && auth ? text.match(/^\/([^\s/]*)(?:\s([\s\S]*))?$/) : null;
  const {methods,error,personal,personalError}=useCatalog(command ? auth : undefined);
  const query=command?.[1].toLowerCase() || "";
  const names=(m:Entry)=>m.title.replaceAll(" ","").toLowerCase();
  const waiting=(!methods&&!error)||(!personal&&!personalError);
  const entries:Entry[]=[...(methods||[]).filter(m=>m.styleTitle || m.operation==="compile-hwpx"),
    ...(personal?.items||[]).filter(m=>m.available!==false)];
  const items=waiting?[]:entries.filter(m=>
    (names(m)+" "+(summary[m.key]?.short || m.description)+" "+m.key).toLowerCase().includes(query))
    .sort((a,b)=>Number(names(b).startsWith(query))-Number(names(a).startsWith(query)) ||
      Number(group(a)==="파일 취합")-Number(group(b)==="파일 취합"));
  const shown=!!command && (waiting || !!items.length || !!error || !!personalError);
  const close=()=>toggle(false);
  const apply=(m:Entry)=>{
    if (!command) return;
    close();
    change(command[2] || "");
    if ("operation" in m && m.operation==="compile-hwpx") weekly();
    else pick(choice(m));
  };
  useLayoutEffect(()=>{
    const menu=box.current, input=field.current;
    if (!menu || !input) return;
    const anchor=input.closest(".composer") || input;
    const viewport=window.visualViewport;
    const place=()=>{
      const r=anchor.getBoundingClientRect(), top=viewport?.offsetTop || 0;
      const before=r.top-top, after=top+(viewport?.height || innerHeight)-r.bottom;
      // On the welcome screen prefer the space below the composer. In a
      // conversation the composer sits at the bottom, above the keyboard.
      const above=before>=after && (!anchor.closest(".landing") || after<320);
      menu.dataset.side=above?"above":"below";
      menu.style.maxHeight=Math.max(72,(above?before:after)-16)+"px";
      menu.style.left=Math.max(8,Math.min(r.left,innerWidth-menu.offsetWidth-8))+"px";
      menu.style.top=Math.max(top+6,above?r.top-menu.offsetHeight-7:r.bottom+7)+"px";
    };
    const outside=(e:Event)=>{
      if (e.target!==input && !menu.contains(e.target as Node)) close();
    };
    const observer=new ResizeObserver(place);
    observer.observe(anchor);
    observer.observe(menu);
    place();
    document.addEventListener("pointerdown",outside,true);
    document.addEventListener("focusin",outside,true);
    viewport?.addEventListener("resize",place);
    viewport?.addEventListener("scroll",place);
    window.addEventListener("scroll",place,true);
    return ()=>{
      observer.disconnect();
      document.removeEventListener("pointerdown",outside,true);
      document.removeEventListener("focusin",outside,true);
      viewport?.removeEventListener("resize",place);
      viewport?.removeEventListener("scroll",place);
      window.removeEventListener("scroll",place,true);
    };
  },[shown,field]);
  function key(e:KeyboardEvent<HTMLTextAreaElement>) {
    if (!shown || e.defaultPrevented || e.shiftKey || e.altKey || e.metaKey || e.ctrlKey) return false;
    if (e.key==="Tab") { close(); return false; }
    if (!["Escape","Enter","ArrowDown","ArrowUp"].includes(e.key)) return false;
    e.preventDefault();
    if (e.key==="Escape") close();
    else if (e.key==="Enter") {
      if (!e.repeat && items[index]) apply(items[index]);
    } else if (items.length) {
      const i=(index+(e.key==="ArrowDown"?1:-1)+items.length)%items.length;
      highlight(i);
      document.getElementById(id+i)?.scrollIntoView({block:"nearest"});
    }
    return true;
  }
  return {key, update:(v:string)=>{
      change(v);
      highlight(0);
      toggle(!!auth && v.startsWith("/") && (active || !text.startsWith("/")));
    },
    aria:shown ? {"aria-controls":id,"aria-autocomplete":"list" as const,
      "aria-activedescendant":items[index]?id+index:undefined} : {},
    menu:shown && createPortal(<div ref={box} className="skill-shortcuts" role="listbox" aria-label="스킬 바로가기" id={id}
        onMouseDown={e=>e.preventDefault()}>
      {waiting && <p role="status">작성법을 불러오는 중…</p>}
      {(error || personalError) && <p role="alert">{error || personalError}</p>}
      {items.map((m,i)=>{
        const info=summary[m.key];
        return <div key={m.key} role="presentation">
          {(!i || group(m)!==group(items[i-1])) && <div className="shortcut-group" aria-hidden="true">{group(m)}</div>}
          <button type="button" tabIndex={-1} role="option" id={id+i} aria-selected={i===index} aria-label={m.title}
            onPointerMove={e=>{if(e.pointerType==="mouse")highlight(i);}} onClick={()=>apply(m)}>
            <Icon name={info?.icon??"book"} size={18}/><b>{m.title}</b><small>{info?.short||m.description}</small>
          </button>
        </div>;
      })}
    </div>,document.body)};
}

function SkillDescription({item}:{item:Method}){
  return <div className="skill-details">
    <h3>{item.title}</h3>
    <p>{summary[item.key]?.purpose??item.description}</p>
    <div className="writing-need"><b>준비하면 좋은 자료</b>{item.inputs}</div>
    {item.operation==="draft-format"&&<p className="stage-note">신규 작성과 전체 보강은 같은 모델이 초안 작성 후 구성과 서식을 정리합니다. 일부만 고칠 때는 나머지 문구와 서식을 유지합니다.</p>}
    {item.method.split("\n").map((line,i)=>line.startsWith("## ") ? <h4 key={i}>{line.slice(3)}</h4> :
      line && <p key={i} className={line.startsWith("- ")?"writing-step":undefined}>{line.replace(/^- /,"")}</p>)}
    <details className="writing-detail">
      <summary>{item.styleTitle} 표현 원칙</summary>
      {item.principles?.split("\n").filter(Boolean).map((t,i)=><p key={i}>{t}</p>)}
      {item.shared&&<><h4>공통 원칙</h4>{item.shared.split("\n").map((t,i)=><p key={i}>{t}</p>)}</>}
    </details>
  </div>;
}

export function SkillLibrary({auth, pick, files, back, close,mode,chooseMode,weekly,open,download}:{
  auth:HostAccess; pick:Pick; files:WritingFiles; back?:()=>void; close:()=>void;
  mode:"auto"|"manual"|"off"; chooseMode:(disable:boolean)=>void;
  weekly:boolean;open:(id:string,name:string)=>void;download:(data:Blob,name:string)=>void;
}) {
  const {methods,error,personal,personalError,reload}=useCatalog(auth);
  const [selected,select]=useState<"new"|"draft"|PersonalSummary>();
  const [current,setCurrent] = useState<Method>();
  const [direct,setDirect] = useState(weekly);
  const compile=direct || current?.operation==="compile-hwpx";
  const local=methods?.find(m=>m.operation==="compile-hwpx");
  if(selected && selected!=="draft" && personal)return <PersonalSkill auth={auth} selected={selected} library={personal}
    files={files} back={()=>{select(undefined);reload();}} close={close} pick={pick}/>;
  const entry=(m:Entry)=><button className="skill-row" key={m.key} onClick={()=>"owned" in m?select(m):setCurrent(m)} aria-label={m.title}>
    <span className="skill-icon"><Icon name={summary[m.key]?.icon??("owned" in m && !m.owned?"people":"book")}/></span>
    <span><b>{m.title}</b>{"owned" in m && !m.owned && m.added && <small className="skill-added">자동 선택</small>}
      <small>{summary[m.key]?.purpose??m.description}</small></span>
    <Icon name="right" size={16}/>
  </button>;
  return <Modal title={compile?"주간업무보고 취합":selected?"스킬 초안 만들기":"작성 스킬"} variant="writing-panel" close={close}>
    <div className="panel-body" key={current?.key||(selected==="draft"?"draft":String(direct))}>
      {(current || back || direct || selected) && <button className="writing-back" onClick={()=>selected ? select(undefined) : direct ? setDirect(false) : current ? setCurrent(undefined) : back?.()}>
        <Icon name="arrow" size={15}/>{current || direct || selected ? "스킬 목록" : "한글 문서"}
      </button>}
      {compile ? <WeeklyCompilation backToChat={()=>{chooseMode(false);close();}} auth={auth} files={files} open={open} download={download} pick={pick} method={local}/> :
       current ? <SkillDescription item={current}/> : selected==="draft" ? <DraftSetup files={files} pick={pick}/> : <>
        <div className="skill-mode-line">
          <div><b>이번 요청</b><p>자동은 기본·내 스킬과 추가한 공유 스킬에서 찾습니다.</p></div>
          <div className="writing-modes">
            <button aria-pressed={mode==="auto"} onClick={()=>chooseMode(false)}>자동</button>
            <button aria-pressed={mode==="off"} onClick={()=>chooseMode(true)}>끄기</button>
          </div>
        </div>
        <div className="skill-create">
          <button className="primary" disabled={!personal} onClick={()=>select("new")}><Icon name="plus" size={16}/>새 스킬</button>
          <button className="secondary" onClick={()=>select("draft")}><Icon name="compose" size={16}/>초안 만들기</button>
        </div>
        {personalError && <p role="alert">{personalError}</p>}
        {personal?.items.some(m=>m.owned) && <><h4>내 스킬</h4>{personal.items.filter(m=>m.owned).map(entry)}</>}
        <h4>문서 작성</h4>
        {error ? <p role="alert">{error}</p> : !methods ? <p role="status">작성법을 불러오는 중…</p> :
          methods.filter(m=>m.styleTitle).map(entry)}
        {personal?.items.some(m=>!m.owned) && <><h4>공유받은 스킬</h4>{personal.items.filter(m=>!m.owned).map(entry)}</>}
        {local&&<><h4>파일 취합 <span>직접 실행</span></h4>{entry(local)}</>}
      </>}
    </div>
    {current && !compile && <div className="doc-foot">
      <small>전송한 뒤에는 자동으로 돌아갑니다.</small>
      <button className="primary" onClick={()=>pick(choice(current))}>이번 작성에 사용<Icon name="arrow" size={16}/></button></div>}
  </Modal>;
}

export function SkillDraft({turn,download,disabled,auth,home,refresh}:{
  turn:Turn; download:(b:Blob,name:string)=>void; disabled:boolean;
  auth:HostAccess; home:string; refresh:()=>Promise<void>;
}) {
  const [open,show]=useState(false);
  const [fields,change]=useState(()=>({
    title:turn.answer.trim().split("\n",1)[0].replace(/^#+\s*/,"").slice(0,80),
    description:"",prompt:turn.answer,
  }));
  const text=fields.prompt;
  const [personal,created]=useState(false);
  const [saving,busy]=useState(false);
  const [saved,mark]=useState("");
  const [notice,issue]=useState("");
  async function save(asSkill:boolean){
    busy(true);
    issue("");
    try {
      if(asSkill){
        await savePrivate(auth,fields);
        created(true);
        return;
      }
      await hostApi(auth,"writing-save",{turn:turn.id,markdown:text});
      mark(text);
      try { await refresh(); }
      catch { issue("저장은 완료됐습니다. 업무공간을 다시 열어 목록을 확인하세요."); }
    } catch(err){issue(explain(err));}
    finally {busy(false);}
  }
  function getFile(){
    const stem=text.trim().split("\n",1)[0].replace(/[^가-힣A-Za-z0-9 _-]/g,"").trim().slice(0,48);
    download(new Blob([text.trim()+"\n"],{type:"text/markdown;charset=utf-8"}),(stem || "갈피")+"-작성스킬.md");
    show(false);
  }
  return <>
    <button className="doc-card" disabled={disabled} onClick={()=>show(true)}>
      <span className="doc-icon"><Icon name="book"/></span>
      <span><b>작성 스킬 검토</b><small>검토한 지침을 내 스킬로 저장하거나 다운로드</small></span>
      <Icon name="arrow" size={16}/>
    </button>
    {open && createPortal(<Modal title="작성 스킬 검토" variant="writing-panel" close={()=>!saving && show(false)}>
      <div className="panel-body">
        <p>과거 실적·고유명사·연락처와 일회성 조건을 확인해 빼 주세요. 이 사본을 수정해도 원래 답변과 첨부는 유지됩니다.</p>
        <fieldset className="skill-form" disabled={saving || personal}>
          <SkillFields fields={fields} review change={patch=>{issue("");change(f=>({...f,...patch}));}}/>
        </fieldset>
        <p className="writing-aside" role="status">{personal ? "나만 사용하는 스킬로 저장했습니다. 스킬 메뉴에서 수정하거나 공유할 수 있습니다." :
          saved===text && saved ? home+"에 사본을 저장했습니다." :
          "검토한 내용만 나만 사용하는 스킬로 저장합니다. 대화와 첨부는 연결되지 않습니다."}</p>
        {notice && <div role="alert">{notice}</div>}
      </div>
      <div className="doc-foot">
        <button className="secondary" disabled={!text.trim() || saving} onClick={getFile}><Icon name="download" size={16}/>다운로드</button>
        <button className="secondary" disabled={!text.trim() || saving || text===saved} onClick={()=>void save(false)}>
          {text===saved && saved ? "저장 완료" : "업무공간에 저장"}</button>
        {personal ? <button className="primary" onClick={()=>show(false)}>확인</button> :
          <button className="primary" disabled={!validFields(fields) || saving} onClick={()=>void save(true)}>내 스킬로 저장</button>}
      </div>
    </Modal>,document.body)}
  </>;
}
