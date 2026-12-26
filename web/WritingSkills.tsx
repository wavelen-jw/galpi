import {useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type RefObject} from "react";
import {createPortal} from "react-dom";
import type {Doc} from "./chatTypes";
import {explain, hostApi, type HostAccess, type WritingSpec} from "./onedit";
import {Icon, Modal, type SymbolName} from "./ui";
import {SkillStudio, type StudioOptions} from "./SkillStudio";
import type {TrialAnswer} from "./SkillTrial";
import {PersonalSkill, skillChoice, type Skill,
  type PersonalCatalog, type PersonalSummary} from "./PersonalSkills";
import {WeeklyCompilation} from "./WeeklyCompilation";

type Method = {key:string; sha256:string; title:string; description:string; inputs:string; method:string;
  styleTitle?:string; principles?:string; shared?:string;version?:number;operation?:string};
export type WritingChoice = {spec:WritingSpec; title:string; hint:string; files:string[]; weekly?:boolean; fromLibrary?:string; layoutPin?:string};
export type WeeklySession = {order:string[]; skipped:string[]; review?:import("./WeeklyCompilation").Review; output?:File};
export type WritingFiles = {
  loadLibrary?:()=>Promise<void>;
  spaces?:import("./workspace").Space[]; library:Doc[]; permit:(id:string, enabled:boolean)=>Promise<void>; studio?:StudioOptions;
  weekly: {current: WeeklySession | undefined};
  saved:Doc[];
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

const categories = ["내 스킬","추가한 공유 스킬","내장 스킬","받은 공유 스킬","파일 취합"] as const;
type Category = typeof categories[number];
function group(m:Entry):Category {
  if ("owned" in m) return m.owned?"내 스킬":m.added?"추가한 공유 스킬":"받은 공유 스킬";
  return m.operation==="compile-hwpx"?"파일 취합":"내장 스킬";
}
const compact = (s:string)=>s.replace(/\s/g,"").toLowerCase();

// A name can contain spaces. Keep the text after a fully typed command.
function afterTitle(text:string,title:string) {
  const name=title.trim(), rest=text.slice(name.length+1);
  if (text.slice(1,name.length+1).toLowerCase()===name.toLowerCase() && (!rest || /^\s/.test(rest)))return rest.slice(1);
}

// Search the same visible metadata in the library and the composer. Keep
// unavailable entries in the library so owners can replace their materials.
function catalogMatches(methods:Method[]|undefined,personal:PersonalCatalog|undefined,text:string,command?:string) {
  const query=compact(text);
  const entries:Entry[]=[...(personal?.items||[]), ...(methods||[]).filter(m=>m.styleTitle || m.operation==="compile-hwpx")];
  const groups=categories.map(label=>({label,items:[] as Entry[],rank:4}));
  const matches=entries.flatMap(m=>{
    if (command && "owned" in m && m.available===false)return [];
    const name=compact(m.title), info=summary[m.key];
    const full=command && afterTitle(command,m.title)!==undefined;
    const rank=full?-m.title.length:name===query?0:name.startsWith(query)?1:name.includes(query)?2:3;
    if (rank===3 && ![m.description,info?.short,info?.purpose,m.key].some(s=>s && compact(s).includes(query)))return [];
    return [{m,rank}];
  });
  for (const {m,rank} of matches.sort((a,b)=>a.rank-b.rank)) {
    const section=groups[categories.indexOf(group(m))];
    if (!section.items.length) section.rank=rank;
    section.items.push(m);
  }
  return groups.filter(g=>g.items.length).sort((a,b)=>a.rank-b.rank);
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
  const waiting=(!methods&&!error)||(!personal&&!personalError);
  const items=!command||waiting?[]:catalogMatches(methods,personal,command[1],text).flatMap(g=>g.items);
  const shown=!!command && (waiting || !!items.length || !!error || !!personalError);
  const close=()=>toggle(false);
  const apply=(m:Entry)=>{
    if (!command) return;
    close();
    change(afterTitle(text,m.title) ?? command[2] ?? "");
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

export function SkillLibrary({auth, pick, files, back, close,mode,chooseMode,weekly,open,download,openTrial,resumeKey}:{
  auth:HostAccess; pick:Pick; files:WritingFiles; back?:()=>void; close:()=>void;
  mode:"auto"|"manual"|"off"; chooseMode:(disable:boolean)=>void;
  resumeKey?:string; openTrial:(answer:TrialAnswer,key:string)=>void; weekly:boolean;open:(id:string,name:string)=>void;download:(data:Blob,name:string)=>void;
}) {
  const {methods,error,personal,personalError,reload}=useCatalog(auth);
  const [selected,select]=useState<PersonalSummary>();
  const [studio,enter]=useState<"new"|Skill|undefined>(resumeKey==="new"?"new":undefined);
  const [resuming,resume]=useState(!!resumeKey && resumeKey!=="new");
  const [resumeError,failResume]=useState("");
  useEffect(()=>{
    if(!resumeKey || resumeKey==="new")return;
    let active=true;
    hostApi<Skill>(auth,"personal-get",{key:resumeKey}).then(item=>{
      if(!active)return;
      if(!item.owned)throw Error("editor_skill_access");
      select(item);enter(item);
    }).catch(e=>{if(active)failResume(explain(e));}).finally(()=>{if(active)resume(false);});
    return ()=>{active=false;};
  },[auth,resumeKey]);
  const [current,setCurrent] = useState<Method>();
  const [direct,setDirect] = useState(weekly);
  const [query,search] = useState("");
  const [category,filter] = useState("전체");
  const reset=()=>{search("");filter("전체");};
  const compile=direct || current?.operation==="compile-hwpx";
  const local=methods?.find(m=>m.operation==="compile-hwpx");
  if(resuming || (studio && !personal && !personalError))return <Modal title="스킬 만들기" variant="writing-panel" close={close}>
    <div className="panel-body" role="status">편집한 초안과 시험 결과를 불러오고 있습니다.</div>
  </Modal>;
  if(studio && files.studio && personal)return <SkillStudio auth={auth} files={files} options={files.studio}
    catalog={[...personal.items,...(methods??[]).filter(m=>m.styleTitle)]} original={studio==="new"?undefined:studio} openTrial={a=>openTrial(a,studio==="new"?"new":studio.key)}
    back={()=>enter(undefined)} saved={item=>{select(item);enter(undefined);}}/>;
  if(selected && personal)return <PersonalSkill auth={auth} selected={selected} library={personal} studio={files.studio?enter:undefined}
    files={files} back={()=>{select(undefined);reload();}} close={close} pick={pick}/>;
  const groups=catalogMatches(methods,personal,query).filter(g=>category==="전체"||category===g.label);
  const waiting=(!methods&&!error)||(!personal&&!personalError);
  const entry=(m:Entry)=><button className="skill-row" key={m.key} onClick={()=>"owned" in m?select(m):setCurrent(m)} aria-label={m.title}>
    <span className="skill-icon"><Icon name={summary[m.key]?.icon??("owned" in m && !m.owned?"people":"book")}/></span>
    <span><b>{m.title}</b>{"owned" in m && m.available===false && <small className="skill-unavailable">자료 확인 필요</small>}
      <small>{summary[m.key]?.purpose??m.description}</small></span>
    <Icon name="right" size={16}/>
  </button>;
  return <Modal title={compile?"주간업무보고 취합":"작성 스킬"} variant="writing-panel" close={close}>
    <div className="panel-body" key={current?.key||String(direct)}>
      {resumeError && <p role="alert">{resumeError}</p>}
      {(current || back || direct || selected) && <button className="writing-back" onClick={()=>selected ? select(undefined) : direct ? setDirect(false) : current ? setCurrent(undefined) : back?.()}>
        <Icon name="arrow" size={15}/>{current || direct || selected ? "스킬 목록" : "한글 문서"}
      </button>}
      {compile ? <WeeklyCompilation backToChat={()=>{chooseMode(false);close();}} auth={auth} files={files} open={open} download={download} pick={pick} method={local}/> :
       current ? <SkillDescription item={current}/> : <>
        <div className="skill-mode-line">
          <div><b>이번 요청</b><p>자동은 기본·내 스킬과 추가한 공유 스킬에서 찾습니다.</p></div>
          <div className="writing-modes">
            <button aria-pressed={mode==="auto"} onClick={()=>chooseMode(false)}>자동</button>
            <button aria-pressed={mode==="off"} onClick={()=>chooseMode(true)}>끄기</button>
          </div>
        </div>
        {files.studio && <div className="skill-create">
          <button className="primary" disabled={!personal} onClick={()=>{reset();enter("new");}}><Icon name="compose" size={16}/>스킬 만들기</button>
          <small>대화와 자료로 지침을 만들고 저장 전에 시험해 보세요.</small>
        </div>}
        <div className="skill-find">
          <label><Icon name="search" size={17}/><input type="search" aria-label="스킬 검색" placeholder="이름 또는 사용 시점"
            value={query} onChange={e=>search(e.target.value)}/></label>
          <select aria-label="스킬 분류" value={category} onChange={e=>filter(e.target.value)}>
            <option>전체</option>{categories.map(label=><option key={label}>{label}</option>)}
          </select>
        </div>
        {waiting && <p role="status">스킬을 불러오는 중…</p>}
        {error && <p role="alert">{error}</p>}
        {personalError && <p role="alert">{personalError}</p>}
        {(error||personalError) && <button className="secondary" onClick={reload}>다시 불러오기</button>}
        {groups.map(({label,items})=>[
          <h4 key={label}>{label} <span>{items.length}</span>{label==="파일 취합"&&"직접 실행"}</h4>,
          ...items.map(entry)
        ])}
        {!waiting && !error && !personalError && !groups.length && <div className="skill-empty">
          <p role="status">{query.trim()?"일치하는 스킬이 없습니다.":
            category==="내 스킬"?"아직 만든 스킬이 없습니다. 스킬 만들기에서 시작하세요.":
            category==="추가한 공유 스킬"?"받은 공유 스킬에서 자동 선택에 추가할 수 있습니다.":
            category==="받은 공유 스킬"?"아직 추가하지 않은 공유 스킬이 없습니다.":"이 분류에 스킬이 없습니다."}</p>
          <button className="secondary" onClick={reset}>전체 보기</button>
        </div>}
      </>}
    </div>
    {current && !compile && <div className="doc-foot">
      <small>전송한 뒤에는 자동으로 돌아갑니다.</small>
      <button className="primary" onClick={()=>pick(choice(current))}>이번 작성에 사용<Icon name="arrow" size={16}/></button></div>}
  </Modal>;
}
