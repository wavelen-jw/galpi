import {useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type RefObject} from "react";
import {createPortal} from "react-dom";
import type {Doc} from "./chatTypes";
import {explain, hostApi, type HostAccess, type WritingSpec} from "./onedit";
import {Icon, Modal, type SymbolName} from "./ui";
import {SkillStudio, type StudioOptions} from "./SkillStudio";
import type {TrialAnswer} from "./SkillTrial";
import {audiences, PersonalSkill, skillChoice, skillUseLabel, type Skill,
  type PersonalCatalog, type PersonalSummary} from "./PersonalSkills";
import {useMarketSources, type MarketFields} from "./MarketFields";
import {WeeklyCompilation} from "./WeeklyCompilation";

type Method = {automatic?:boolean;key:string; sha256:string; title:string; description:string; inputs:string;
  short:string; field:string; aliases:string[]; example:string; styleTitle?:string; version?:number; operation?:string};
export type WritingChoice = {spec:WritingSpec; connection?:MarketFields["connection"]; title:string; hint:string; files:string[]; weekly?:boolean; fromLibrary?:string; layoutPin?:string};
export type WeeklySession = {order:string[]; skipped:string[]; review?:import("./WeeklyCompilation").Review; output?:File};
export type WritingFiles = {
  openSkillMarket?:(query:string)=>void;
  loadLibrary?:()=>Promise<void>;
  spaces?:import("./workspace").Space[]; library:Doc[]; permit:(id:string, enabled:boolean)=>Promise<void>; studio?:StudioOptions;
  weekly: {current: WeeklySession | undefined};
  saved:Doc[];
  prepareSummary:(ids:string[],tableOnly?:boolean)=>boolean; originals:Doc[]; workspace:string; keep:(file:File)=>Promise<string>;
  files:Doc[]; pending:boolean;
};
type Pick = (choice:WritingChoice)=>void;
// Public titles, examples and search aliases are shared with the tool market.
// The browser only supplies presentation icons. Personal skills retain their own metadata.
const methodIcons:Record<string,SymbolName> = {
  "public-report":"report", press:"file", spoken:"quote",
};
type Entry = Method | PersonalSummary;
function skillIcon(m:Entry):SymbolName {
  if ("owned" in m) return methodIcons[m.documentStyle??""] ?? (m.owned ? "book" : "people");
  return m.operation==="compile-hwpx" ? "copy" : "book";
}
function names(m:Entry):string[] {
  return "owned" in m ? [m.title,...(m.tags??[]),...(m.command?[m.command]:[])] : [m.title,...(m.aliases??[])];
}
function choice(m:Entry):WritingChoice {
  if ("owned" in m) return skillChoice(m);
  return {spec:{key:m.key,sha256:m.sha256},title:"작성 스킬 · "+m.title,files:[],hint:m.inputs};
}
export async function marketSkill(auth:HostAccess,id:string,sha256:string,add:boolean,signal?:AbortSignal) {
  if(id.startsWith("personal-")){
    const item=await hostApi<Skill>(auth,"personal-get",{key:id},signal);
    if(item.sha256!==sha256 || item.available===false || (item.removed&&!add))throw Error("editor_writing_changed");
    if(add)await hostApi(auth,"personal-add",{key:id,sha256,added:true},signal);
    return choice(item);
  }
  const item=(await hostApi<Method[]>(auth,"writing-skills",{},signal)).find(m=>m.key===id&&m.sha256===sha256);
  if(!item)throw Error("editor_writing_changed");
  return item.operation==="compile-hwpx"?undefined:choice(item);
}

function useCatalog(auth?:HostAccess) {
  const [methods,setMethods] = useState<Method[]>();
  const [personal,setPersonal] = useState<PersonalCatalog>();
  const [error,issue] = useState("");
  const [personalError,warn] = useState("");
  const [revision,refresh]=useState(0);
  useEffect(()=>{
    const changed=()=>refresh(r=>r+1);
    window.addEventListener("galpi-skills-changed",changed);
    return ()=>window.removeEventListener("galpi-skills-changed",changed);
  },[]);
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
  // Drop the previous list before the return-focus effect can select a row
  // that the pending catalog refresh will immediately unmount.
  function reload() {
    setMethods(undefined);setPersonal(undefined);
    issue("");warn("");
    refresh(r=>r+1);
  }
  return {methods,error,personal,personalError,reload};
}

// Present all authorized skills together. Origin is a filter, not a second market.
const categories = ["내 스킬","직접 만든 스킬","추가한 공유 스킬","직접 실행","받은 공유 스킬"] as const;
function origin(m:Entry):typeof categories[number] {
  if ("owned" in m) return m.owned?"직접 만든 스킬":m.added?"추가한 공유 스킬":"받은 공유 스킬";
  return "직접 실행";
}
const groupsByUse=["자동 선택 가능","직접 선택","직접 실행","자료 확인 필요"] as const;
function group(m:Entry):typeof groupsByUse[number] {
  if (!("owned" in m))return m.operation==="compile-hwpx"?"직접 실행":m.automatic===false?"직접 선택":"자동 선택 가능";
  if (m.available===false)return "자료 확인 필요";
  return m.automatic?"자동 선택 가능":"직접 선택";
}
const compact = (s:string)=>s.normalize("NFKC").replace(/\s/g,"").toLowerCase();

// A name can contain spaces. Keep the text after a fully typed command.
function afterTitle(text:string,title:string) {
  const name=title.trim(), rest=text.slice(name.length+1);
  if (text.slice(1,name.length+1).toLowerCase()===name.toLowerCase() && (!rest || /^\s/.test(rest)))return rest.slice(1);
}

// Search the same visible metadata in the library and the composer. Keep
// unavailable entries in the library so owners can replace their materials.
function catalogMatches(methods:Method[]|undefined,personal:PersonalCatalog|undefined,text:string,command?:string,category="전체") {
  const query=compact(text);
  const entries:Entry[]=[...(personal?.items||[]), ...(methods||[]).filter(m=>m.styleTitle || m.operation==="compile-hwpx")];
  const groups=groupsByUse.map(label=>({label,items:[] as Entry[],rank:4}));
  const matches=entries.flatMap(m=>{
    if ("owned" in m && m.removed)return [];
    if (category==="내 스킬") {
      if ("owned" in m ? !m.owned&&!m.added : !!m.operation)return [];
    } else if (category!=="전체" && category!==origin(m))return [];
    if (command && "owned" in m && m.available===false)return [];
    const rank=Math.min(...names(m).map(title=>{
      if (command && afterTitle(command,title)!==undefined) return -title.length;
      const name=compact(title);
      return name===query?0:name.startsWith(query)?1:name.includes(query)?2:3;
    }));
    const fields="owned" in m ? [m.outputType,m.short,...(m.tags??[])] : [m.short,m.field,m.example];
    if (rank===3 && ![m.description,m.key,...fields].some(s=>s && compact(s).includes(query)))return [];
    return [{m,rank}];
  });
  for (const {m,rank} of matches.sort((a,b)=>a.rank-b.rank)) {
    const section=groups[groupsByUse.indexOf(group(m))];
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
    const full=names(m).sort((a,b)=>b.length-a.length).find(title=>afterTitle(text,title)!==undefined);
    change((full && afterTitle(text,full)) ?? command[2] ?? "");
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
        return <div key={m.key} role="presentation">
          {(!i || group(m)!==group(items[i-1])) && <div className="shortcut-group" aria-hidden="true">{group(m)}</div>}
          <button type="button" tabIndex={-1} role="option" id={id+i} aria-selected={i===index} aria-label={m.title}
            onPointerMove={e=>{if(e.pointerType==="mouse")highlight(i);}} onClick={()=>apply(m)}>
            <Icon name={skillIcon(m)} size={18}/><b>{m.title}</b><small>{"owned" in m?m.description:m.short||m.description}</small>
          </button>
        </div>;
      })}
    </div>,document.body)};
}

function SkillDescription({item}:{item:Method}){
  return <div className="skill-details">
    <h3>{item.title}</h3>
    <p>{item.description}</p>
    <div className="writing-need"><b>준비하면 좋은 자료</b>{item.inputs}</div>
    {!item.operation&&<p className="stage-note">먼저 내용을 작성한 뒤 지정 서식으로 완성합니다. 최초 원고도 확인할 수 있습니다. 일부만 고칠 때는 지정한 범위만 수정합니다.</p>}
    {item.example && <><h4>사용 예</h4><p className="writing-step">{item.example}</p></>}
  </div>;
}

function matchText(text:string,query:string) {
  const word=query.trim();
  const index=word ? text.toLowerCase().indexOf(word.toLowerCase()) : -1;
  return index<0 ? text : <>{text.slice(0,index)}<mark>{text.slice(index,index+word.length)}</mark>{text.slice(index+word.length)}</>;
}

export function SkillLibrary({auth, pick, files, back, close,mode,activeSkill,chooseMode,weekly,open,download,openTrial,resumeKey,detailKey}:{
  auth:HostAccess; pick:Pick; files:WritingFiles; back?:()=>void; close:()=>void;
  activeSkill?:string; mode:"auto"|"manual"|"off"; chooseMode:(disable:boolean)=>void;
  detailKey?:string; resumeKey?:string; openTrial:(answer:TrialAnswer,key:string)=>void; weekly:boolean;open:(id:string,name:string)=>void;download:(data:Blob,name:string)=>void;
}) {
  const {methods,error,personal,personalError,reload}=useCatalog(auth);
  const [selected,select]=useState<PersonalSummary>();
  const [studio,enter]=useState<"new"|Skill|undefined>(resumeKey==="new"?"new":undefined);
  const [resuming,resume]=useState(!!detailKey || !!resumeKey && resumeKey!=="new");
  const [resumeError,failResume]=useState("");
  useEffect(()=>{
    if(!detailKey&&(!resumeKey || resumeKey==="new"))return;
    let active=true;
    hostApi<Skill>(auth,"personal-get",{key:detailKey??resumeKey}).then(item=>{
      if(!active)return;
      if(detailKey){select(item);return;}
      if(!item.owned)throw Error("editor_skill_access");
      select(item);enter(item);
    }).catch(e=>{if(active)failResume(explain(e));}).finally(()=>{if(active)resume(false);});
    return ()=>{active=false;};
  },[auth,resumeKey,detailKey]);
  const [current,setCurrent] = useState<Method>();
  const [direct,setDirect] = useState(weekly);
  const listBody=useRef<HTMLDivElement>(null);
  const createButton=useRef<HTMLButtonElement>(null);
  const returnScroll=useRef<number|undefined>(undefined);
  const returnSkill=useRef<string|undefined>(undefined);
  useLayoutEffect(()=>{
    if(studio || selected || current || returnScroll.current===undefined || !listBody.current)return;
    const list=listBody.current;
    const row=returnSkill.current
      ? Array.from(list.querySelectorAll<HTMLButtonElement>(".skill-row")).find(b=>b.dataset.skill===returnSkill.current)
      : createButton.current;
    if(!row && ((!methods&&!error)||(!personal&&!personalError)))return;
    list.scrollTop=returnScroll.current;
    (row??list.querySelector("input"))?.focus({preventScroll:true});
    returnScroll.current=undefined;
    returnSkill.current=undefined;
  },[studio,selected,current,methods,personal,error,personalError]);
  const [query,search] = useState("");
  const [category,filter] = useState("전체");
  const [tag,setTag]=useState("");
  const [output,setOutput]=useState("");
  const [audience,setAudience]=useState("");
  const resetFilters=()=>{setTag("");setOutput("");setAudience("");};
  const reset=()=>{search("");filter("전체");resetFilters();};
  const sources=useMarketSources(auth,files.studio?.model,files.workspace,
    !selected && !studio && !current && !direct && !!personal?.items.some(m=>m.connection));
  const compile=direct || current?.operation==="compile-hwpx";
  const local=methods?.find(m=>m.operation==="compile-hwpx");
  if(resuming || (studio && !personal && !personalError))return <Modal title="스킬 만들기" variant="writing-panel" close={close}>
    <div className="panel-body" role="status">편집한 초안과 시험 결과를 불러오고 있습니다.</div>
  </Modal>;
  if(studio && files.studio && personal)return <SkillStudio auth={auth} files={files} options={files.studio}
    catalog={personal.items.filter(m=>!m.removed)} original={studio==="new"?undefined:studio} openTrial={a=>openTrial(a,studio==="new"?"new":studio.key)}
    back={()=>enter(undefined)} saved={item=>{select(item);enter(undefined);}}/>;
  if(selected && personal)return <PersonalSkill auth={auth} activeSkill={activeSkill} selected={selected} library={personal} studio={files.studio?enter:undefined}
    files={files} back={()=>{select(undefined);reload();}} close={close} pick={pick}/>;
  const shelf=personal?.items.filter(m=>!m.removed)??[];
  const options=(values:string[])=>[...new Set(values)].sort((a,b)=>a.localeCompare(b,"ko"));
  const tags=options(shelf.flatMap(m=>m.tags??[]));
  const outputs=options(shelf.map(m=>m.outputType??"").filter(Boolean));
  const sharedBy=(m:PersonalSummary)=>m.viaMarket?"market":m.owned && m.audience==="all" && !personal?.canShareAll?"paused":m.audience;
  const labels={...audiences,market:"업무도구 마켓",paused:"전체 공유 중지됨"};
  const sharing=options(shelf.map(sharedBy));
  const visible=shelf.filter(m=>(!tag || m.tags?.includes(tag)) && (!output || m.outputType===output) &&
    (!audience || sharedBy(m)===audience));
  const groups=catalogMatches(tag||output||audience?[]:methods,personal && {...personal,items:visible},query,undefined,category);
  const waiting=(!methods&&!error)||(!personal&&!personalError);
  const entry=(m:Entry)=>{
    const skill="owned" in m?m:undefined;
    const linked=skill?.connection;
    const source=linked && sources.items.find(s=>s.id===linked.id);
    return <button className="skill-row" key={m.key} data-skill={m.key} onClick={()=>{
      returnSkill.current=m.key;
      returnScroll.current=listBody.current?.scrollTop;
      if("owned" in m)select(m);
      else setCurrent(m);
    }} aria-label={m.title+(activeSkill===m.key?" 적용 중":"")}>
    <span className="skill-icon"><Icon name={skillIcon(m)}/></span>
    <span className="market-summary"><b>{matchText(m.title,query)}</b>{activeSkill===m.key&&<small>적용 중</small>}{skill?.available===false && <small className="skill-unavailable">자료 확인 필요</small>}
      <small>{matchText(m.description,query)}</small>
      {skill ? <span className="market-meta">
        <span>{origin(skill)}</span><span>{labels[sharedBy(skill)]}</span>
        {skill.updatedEdition && <span className="market-update">새 판본 검토</span>}
        {skill.outputType && <span>{matchText(skill.outputType,query)}</span>}
        {skill.tags?.map(t=><span key={t}>#{matchText(t,query)}</span>)}
        {skill.attached && <span>참고 자료</span>}
        {linked && <span className={!source && !sources.loading?"market-update":""}>
          {source?.name || (sources.loading?"자료원 확인 중":sources.error?"자료원 확인 필요":"자료원 이용 불가")} · {linked.required?"필수":"선택"}</span>}
      </span> : <span className="market-meta"><span>직접 실행</span></span>}
    </span>
    <Icon name="right" size={16}/>
    </button>;
  };
  return <Modal title={compile?local?.title??"파일 합치기":"작성 스킬"} variant="writing-panel" close={close}>
    <div ref={listBody} className="panel-body" key={current?.key||String(direct)}>
      {resumeError && <p role="alert">{resumeError}</p>}
      {(current || back || direct || selected) && <button className="writing-back" onClick={()=>selected ? select(undefined) : direct ? setDirect(false) : current ? setCurrent(undefined) : back?.()}>
        <Icon name="arrow" size={15}/>{current || direct || selected ? "스킬 목록" : "한글 문서"}
      </button>}
      {compile ? <WeeklyCompilation backToChat={()=>{chooseMode(false);close();}} auth={auth} files={files} open={open} download={download} pick={pick} method={local}/> :
       current ? <SkillDescription item={current}/> : <>
        <div className="skill-mode-line">
          <div><b>이번 요청</b><p>자동은 요청에 맞는 스킬을 찾습니다. 아래에서 직접 고를 수도 있습니다.</p></div>
          <div className="writing-modes">
            <button aria-pressed={mode==="auto"} onClick={()=>chooseMode(false)}>자동</button>
            <button aria-pressed={mode==="off"} onClick={()=>chooseMode(true)}>끄기</button>
          </div>
        </div>
        <div className="skill-shortcuts-nav">
          {!back && files.openSkillMarket && <button className="secondary" aria-haspopup="dialog" onClick={()=>files.openSkillMarket?.(query)}>
            <Icon name="panel" size={16}/>업무도구에서 찾기</button>}
          {files.studio && <button ref={createButton} className="primary" disabled={!personal} onClick={()=>{
            returnScroll.current=listBody.current?.scrollTop;
            enter("new");
          }}>
            <Icon name="compose" size={16}/>스킬 만들기</button>}
        </div>
        <div className="skill-find">
          <label><Icon name="search" size={17}/><input type="search" aria-label="스킬 검색" placeholder="이름, 용도, 태그, 결과물"
            value={query} onChange={e=>search(e.target.value)}/></label>
          <select aria-label="스킬 분류" value={category} onChange={e=>{filter(e.target.value);resetFilters();}}>
            <option>전체</option>{categories.map(label=><option key={label}>{label}</option>)}
          </select>
        </div>
        {category!=="직접 실행" && !!(tags.length || outputs.length || sharing.length>1 || tag || output || audience) &&
          <details className="skill-refine">
          <summary>태그·결과물·공유 범위{(tag||output||audience)&&" · 필터 적용 중"}</summary>
          <div className="market-filters">
          {!!(tags.length || tag) && <select aria-label="업무 태그 필터" value={tag} onChange={e=>setTag(e.target.value)}>
            <option value="">모든 업무 태그</option>{tags.map(t=><option key={t}>{t}</option>)}
          </select>}
          {!!(outputs.length || output) && <select aria-label="결과물 유형 필터" value={output} onChange={e=>setOutput(e.target.value)}>
            <option value="">모든 결과물</option>{outputs.map(t=><option key={t}>{t}</option>)}
          </select>}
          {(sharing.length>1 || audience) && <select aria-label="공유 범위 필터" value={audience} onChange={e=>setAudience(e.target.value)}>
            <option value="">모든 공유 범위</option>
            {Object.entries(labels).filter(([key])=>sharing.includes(key)).map(([k,v])=><option key={k} value={k}>{v}</option>)}
          </select>}
          {(tag || output || audience) && <button onClick={resetFilters}>필터 해제</button>}
          </div>
        </details>}
        {waiting && <p role="status">스킬을 불러오는 중…</p>}
        {error && <p role="alert">{error}</p>}
        {personalError && <p role="alert">{personalError}</p>}
        {(error||personalError) && <button className="secondary" onClick={reload}>다시 불러오기</button>}
        {groups.map(({label,items})=>[
          <h4 key={label}>{label} <span>{items.length}</span></h4>,
          ...items.map(entry)
        ])}
        {!waiting && !error && !personalError && !groups.length && <div className="skill-empty">
          <p role="status">{query.trim() || tag || output || audience?"일치하는 스킬이 없습니다.":
            category==="내 스킬"?"업무도구에서 스킬을 등록하세요.":
            category==="직접 만든 스킬"?"아직 만든 스킬이 없습니다. 스킬 만들기에서 시작하세요.":
            category==="추가한 공유 스킬"?"업무도구에서 공유 스킬을 내 스킬에 등록할 수 있습니다.":
            category==="받은 공유 스킬"?"아직 추가하지 않은 공유 스킬이 없습니다.":"이 분류에 스킬이 없습니다."}</p>
          <button className="secondary" onClick={reset}>전체 보기</button>
        </div>}
      </>}
    </div>
    {current && !compile && <div className="doc-foot">
      <small>전송한 뒤에는 자동으로 돌아갑니다.</small>
      <button className="primary" onClick={()=>pick(choice(current))}>{skillUseLabel(current.key,activeSkill)}<Icon name="arrow" size={16}/></button></div>}
  </Modal>;
}
