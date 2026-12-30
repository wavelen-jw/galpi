import {chatTime} from "./ChatDiscovery";
import {AccountManager} from "./EmailLogin";
import { Fragment, memo, useEffect, useLayoutEffect, useRef, useState, type DragEvent, type PointerEvent } from "react";
import { hosted } from "./site";
import { SERVICE_NAME } from "./serviceName";
import { Brand, Icon, Modal, Popover, useAction } from "./ui";
import type { Chat, Demo, Example, Me } from "./chatTypes";

// Preserve published group IDs, order and #example= links across frontend builds.
export const sections = [
  ["reference", "정답지 대화"],
  ["luna", "GPT-6 Luna · 답변 비교"],
  ["gemma", "Gemma 4 31B · 답변 비교"],
  ["inkling", "Inkling 2 Small · 답변 비교"],
  ["solar", "Solar Mini 4.5 · 답변 비교"],
] as const;
export function groupOf(item: Example) {
  return item.kind === "chatnext" || item.kind === "direct" ? "luna" : item.kind;
}
export function exampleTitle(item: Example) {
  if (item.kind === "chatnext") return item.title + " · Chat Next";
  if (item.kind === "direct") return item.title + " · API 직접";
  return item.title;
}
export const shortcut = navigator.platform.includes("Mac") ? "⌘" : "Ctrl";
type Project = { space?:string; parent?:string; id:string; title:string; collapsed?:boolean };
type Activity = Chat & { head:string; head_status:string; kind:"compose"|"edit"|"answer"|"policy_content"|"policy_format"; started:number };
export type Navigation = { version:number; projects:Project[]; manual:string[]; populatedCollapsed?:string[]; more?:string[]; cursor?:string; running?:boolean; activity?:Activity[] };

function taskLabel(task:Activity) {
  const subject = task.kind.startsWith("policy_") ? "기획보고서" : task.kind==="answer" ? "답변" : task.kind==="edit" ? "수정안" : "문서 초안";
  switch (task.head_status) {
    case "running":
      if(task.kind==="policy_content")return "1/2 초안 작성 중";
      if(task.kind==="policy_format")return "2/2 서식 정리 중";
      return subject+" 작성 중";
    case "completed": return subject+" 완료";
    case "incomplete": return subject+" 일부 작성";
    case "cancelled": return "작업 중지됨";
    case "interrupted": return "작업 끊김";
    default: return "작업 실패";
  }
}

export function TaskUpdates({tasks, current, load, blocked}:{
  tasks:Activity[]; current?:string; load:(chat:Chat)=>void; blocked:boolean;
}) {
  const [anchor, setAnchor]=useState<HTMLElement|null>(null);
  const running=tasks.some(t=>t.head_status==="running");
  const [now,tick]=useState(()=>Date.now());
  useEffect(()=>{
    if(!running)return;
    const timer=setInterval(()=>tick(Date.now()),1000);
    return ()=>clearInterval(timer);
  },[running]);
  const reports=tasks.filter(t=>t.kind.startsWith("policy_")&&t.head_status==="completed").length;
  const label=tasks.length===1 ? taskLabel(tasks[0]) : reports ? "보고서 "+reports+"건 완료" : "작업 알림 "+tasks.length;
  // Keep an open menu stable if a task finishes while the user is choosing.
  if(!anchor && tasks.length===1 && tasks[0].id!==current){
    const task=tasks[0];
    const title=label+" · "+task.title+" 대화로 이동";
    return <button className="task-updates" title={title} aria-label={title} disabled={blocked} onClick={()=>load(task)}>
      <span role="status">{label}</span><Icon name="arrow" size={14}/>
    </button>;
  }
  return <>
    <button className="task-updates" aria-expanded={!!anchor} aria-label={"작업 내역 · "+label}
      onClick={e=>setAnchor(anchor ? null : e.currentTarget)}>
      <span role="status">{label}</span><Icon name="down" size={14}/>
    </button>
    {anchor && <Popover anchor={anchor} label="작업 내역" align="end" close={()=>setAnchor(null)}>
      {tasks.map(t=><button className="task-entry" key={t.head} disabled={blocked} onClick={()=>load(t)}>
        <small>{taskLabel(t)}{t.head_status==="running" && " · "+Math.max(0,Math.floor(now/1000)-t.started)+"초"}</small>
        <span>{t.title}</span>
      </button>)}
    </Popover>}
  </>;
}
export type Change =
  | {action:"collapseProject"; id:string; collapsed:boolean}
  | {action:"addProject"; title:string; id?:string}
  | {action:"renameProject"|"rename"; id:string; title:string}
  | {action:"deleteProject"|"unpin"|"resetOrder"; id:string}
  | {action:"moveProject"; id:string; anchor:string; after:boolean}
  | {action:"move"; id:string; to:string; anchor?:string; after?:boolean};
export type RecentDocument={key:string;name:string;source?:string;chat?:string;chats?:string[];bucket?:string;recent?:boolean;more?:boolean;team?:string;doc?:string;pinned:boolean;touched:number};
type Props = {
  draftLabels:ReadonlyMap<string,string>;
  documents?:RecentDocument[];
  olderDocuments:(last:RecentDocument)=>Promise<RecentDocument[]>;
  visit:(d:RecentDocument,pin?:boolean)=>void;
  demo: Demo; me: Me | null; list: Chat[]; visible?: string; activeSpace?:string; blocked: boolean; navigationBlocked:boolean; listBusy:boolean; listError:string;
  archive: Example[] | null; logout: () => void; unlock: () => void; lock: () => void;
  show: (e: Example) => void; load: (chat: Chat) => void; start: (project?:Project) => void;

  coauthor?:()=>void; works?:()=>void; collections?:()=>void; weekly?:()=>void;
  market?:()=>void;
  more:()=>void; trash?:()=>void;
  invitations:number; openSpace:(name:string)=>void; settings: (page:"library"|"memories",invites?:boolean) => void;
  close: () => void; mobile: boolean; search:()=>void;
  dark:boolean; theme:()=>void;
  listState:"loading"|"ready"|"failed"; reload:()=>void;
  navigation: Navigation; change:(op: Change) => void; remove:(chat:Chat)=>void;
};

type Menu = {anchor:HTMLElement} & ({type:"account"} | {type:"chat"; row:Chat} | {type:"project"; row:Project});
type Form = {type:"addProject"; chatId?:string} | {type:"renameProject"|"deleteProject"; row:Project} | {type:"rename"|"move"; row:Chat};
type Drag = {id:string; project:boolean};
const avatarColors = ["#80659b","#506f94","#477971","#996078","#926649","#666e94","#63764b"];
function Avatar({name}:{name:string}) {
  const letters=Array.from(name.normalize("NFC").replace(/\s/g,""));
  if(!letters.length) return <span className="avatar" aria-hidden="true"><Icon name="user" size={16}/></span>;
  // Keep the same muted colour across devices without saving a profile image.
  const seed=letters.reduce((hash,c)=>(hash*31+c.codePointAt(0)!)>>>0,0);
  return <span className="avatar initial" aria-hidden="true" style={{backgroundColor:avatarColors[seed%avatarColors.length]}}>
    {letters[1]??letters[0]}
  </span>;
}

const group = (c:Chat) => c.pinned ? "pinned" : c.project ?? "recent";

function dropAt(item:Drag, position:HTMLElement, y:number):Change|undefined {
  const {anchor, group:to, folder}=position.dataset;
  const rect=position.getBoundingClientRect();
  const after=y>rect.top+rect.height/2;
  if(item.project) {
    if(folder && folder!==item.id) return {action:"moveProject",id:item.id,anchor:folder,after};
  } else if(to && anchor!==item.id) return {action:"move",id:item.id,to,anchor,after};
}

// Touch users can scroll over the title or drag the trailing handle. Only
// drags started in this list can move an item, never external text or files.
function useReorder(commit:Props["change"],enabled:boolean) {
  const drag=useRef<Drag|null>(null);
  const touch=useRef<{x:number;y:number;item:Drag}|null>(null);
  const highlight=useRef<HTMLElement|null>(null);
  const ignore=useRef(false);
  function clear(){
    highlight.current?.removeAttribute("data-drop");
    highlight.current=null;
  }
  function reset(){drag.current=null;touch.current=null;clear();}
  function over(node:HTMLElement|null,y:number){
    clear();
    const box=node?.closest<HTMLElement>("[data-group]");
    if(!box || !drag.current || !enabled)return;
    const op=dropAt(drag.current,box,y);
    if(!op)return;
    highlight.current=box;
    box.dataset.drop="anchor" in op && op.anchor ? op.after ? "after":"before" : "in";
    return op;
  }
  const row=(item:Drag)=>({
    draggable:enabled,
    onDragStart:(e:DragEvent)=>{
      drag.current=item;
      e.dataTransfer.setData("application/x-galpi-row","move");
      e.dataTransfer.effectAllowed="move";
    },onDragEnd:reset,
  });
  const handle=(item:Drag)=>({
    onPointerDown:(e:PointerEvent<HTMLButtonElement>)=>{
      ignore.current=false;
      if(!enabled || !e.isPrimary || e.button!==0 || e.pointerType==="mouse") return;
      touch.current={x:e.clientX,y:e.clientY,item};
      e.currentTarget.setPointerCapture(e.pointerId);
    },
    onPointerMove:(e:PointerEvent)=>{
      const initial=touch.current;
      if(!initial || Math.hypot(initial.x-e.clientX,initial.y-e.clientY)<7 && !drag.current)return;
      ignore.current=true;
      drag.current=initial.item;
      const node=document.elementFromPoint(e.clientX,e.clientY) as HTMLElement|null;
      const nav=node?.closest("nav");
      if(nav){
        const r=nav.getBoundingClientRect();
        if(e.clientY<r.top+36)nav.scrollTop-=15;
        else if(e.clientY>r.bottom-36)nav.scrollTop+=15;
      }
      over(node,e.clientY);
    },
    onPointerUp:(e:PointerEvent<HTMLButtonElement>)=>{
      if(!touch.current || !e.isPrimary)return;
      if(drag.current){
        const op=over(document.elementFromPoint(e.clientX,e.clientY) as HTMLElement|null,e.clientY);
        if(op)commit(op);
      } else {
        // Some mobile browsers suppress click on the first tap following a drag.
        // Tap on pointerup, then ignore the optional compatibility click.
        ignore.current=true;
        e.currentTarget.click();
      }
      reset();
    },
    onPointerCancel:reset,
    onClickCapture:(e:React.MouseEvent)=>{
      if(ignore.current && e.detail>0){ e.stopPropagation();ignore.current=false; }
    },
  });
  const container={
    onDragOver:(e:DragEvent)=>{
      if(over(e.target as HTMLElement,e.clientY)){e.preventDefault();e.dataTransfer.dropEffect="move";}
    },
    onDragLeave:clear,
    onDrop:(e:DragEvent)=>{
      const op=over(e.target as HTMLElement,e.clientY);
      reset();
      if(op){e.preventDefault();commit(op);}
    },
  };
  return {row,handle,container};
}

export function Sidebar(p: Props) {
  const start=useAction(()=>p.coauthor?.());
  const tools=useAction(()=>p.market?.());
  return <SidebarView {...p} market={p.market?tools:undefined} visit={useAction(p.visit)} coauthor={p.coauthor?start:undefined}
    logout={useAction(p.logout)} unlock={useAction(p.unlock)} lock={useAction(p.lock)}
    show={useAction(p.show)} load={useAction(p.load)} start={useAction(p.start)}
    settings={useAction(p.settings)} close={useAction(p.close)} search={useAction(p.search)}
    more={useAction(p.more)} theme={useAction(p.theme)} reload={useAction(p.reload)}
    change={useAction(p.change)} remove={useAction(p.remove)}/>;
}

// Disclosure state belongs to each list. Changing filters should not collapse
// an expanded section or change the height above a remembered scroll position.
function useListGroups(mode:string) {
  const [groups,setGroups]=useState<Record<string,Set<string>>>({});
  function update(change:(previous:Set<string>)=>Set<string>){
    setGroups(old=>({...old,[mode]:change(old[mode]??new Set<string>())}));
  }
  return [groups[mode]??new Set<string>(),update] as const;
}

const SidebarView = memo(function SidebarView(p: Props) {
  const aside=useRef<HTMLElement>(null);
  const [menu, popup]=useState<Menu|null>(null);
  const [manage,manager]=useState<"members"|"devices"|null>(null);
  const [form, edit]=useState<Form|null>(null);

  const renameOrigin=useRef<string|null>(null);
  useEffect(()=>{
    if(form?.type==="rename") renameOrigin.current=form.row.id;
    if(form || p.blocked || !renameOrigin.current) return;
    const button=aside.current?.querySelector<HTMLButtonElement>(
      `[data-anchor="${CSS.escape(renameOrigin.current)}"] .row-more`);
    renameOrigin.current=null;
    button?.focus({preventScroll:true});
  },[form,p.blocked]);
  const [filter,show]=useState("전체");
  const mode=p.documents?filter:"전체";
  const [folded, fold]=useListGroups(mode);
  const {projects,manual}=p.navigation;

  const groups=new Map<string,Chat[]>();
  p.list.forEach(c=>{
    const k=group(c);
    if(!groups.has(k))groups.set(k,[]);
    groups.get(k)!.push(c);
  });
  const rows=(key:string)=>groups.get(key)??[];
  const reveal=(key:string)=>fold(prev=>{const n=new Set(prev);n.delete(key);return n;});
  function change(op:Change){
    if(p.blocked)return;
    if(op.action==="addProject")show("전체");
    if(op.action==="addProject" || (op.action==="move" && projects.some(f=>f.id===op.to)))reveal("sections");
    if(op.action==="move"||op.action==="unpin"){
      const dest=op.action==="move"?op.to:p.list.find(c=>c.id===op.id)?.project??"recent";
      reveal(dest);
    }
    edit(null);
    p.change(op);
  }
  const dnd=useReorder(change,hosted && !p.blocked);
  useEffect(()=>{if(p.mobile) aside.current?.querySelector("button")?.focus();},[p.mobile]);
  useEffect(()=>{const row=p.list.find(c=>c.id===p.visible);if(row){reveal(group(row));}},[p.visible]);

  function option(e:React.MouseEvent<HTMLElement>,next:Menu){
    popup(menu?.anchor===e.currentTarget?null:next);
  }
  function toggle(key:string){
    fold(prev=>{const n=new Set(prev);if(n.has(key))n.delete(key);else n.add(key);return n;});
  }
  function title(key:string,label:string){
    return <div className="section-title" data-group={key}>
      <button aria-expanded={!folded.has(key)} onClick={()=>toggle(key)}>
        {label}<Icon name={folded.has(key)?"right":"down"} size={13}/>
      </button>
      {manual.includes(key) && <button className="reset-order"
          disabled={p.blocked} onClick={()=>change({action:"resetOrder",id:key})}>최신순으로 복원</button>}
    </div>;
  }
  const [expanded,expand]=useListGroups(mode);
  const listNav=useRef<HTMLElement>(null);
  const offsets=useRef(new Map<string,number>());
  useLayoutEffect(()=>{
    const nav=listNav.current;
    if(nav)nav.scrollTop=offsets.current.get(mode)??0;
  },[mode]);
  const [limit,setLimit]=useState(10);
  const [older,setOlder]=useState<{base:Props["documents"];items:RecentDocument[];status:"idle"|"loading"|"error"}>();
  const page=older?.base===p.documents?older:undefined;
  // Reuse the sidebar's first 50 entries. Section-only extras do not count as history pages.
  const history=mode==="문서"?(p.documents??[]).filter(d=>d.recent!==false).concat(page?.items??[]):[];
  const last=history.at(-1);
  const hasMore=limit<history.length||last?.more;
  async function moreDocuments(){
    if(!hasMore||!last||page?.status==="loading")return;
    if(limit<history.length){setLimit(limit+10);return;}
    const base=p.documents,items=page?.items??[];
    setOlder({base,items,status:"loading"});
    try{
      const next=await p.olderDocuments(last);
      setOlder({base,items:[...items,...next],status:"idle"});
      setLimit(limit+10);
    }catch{setOlder({base,items,status:"error"});}
  }
  const chatGroups=new Map(p.list.map(c=>[c.id,group(c)]));
  const bySpace=new Map<string,RecentDocument[]>();
  const byGroup=new Map<string,RecentDocument[]>(),byChat=new Map<string,RecentDocument[]>();
  for(const d of p.documents??[]){
    const space=d.bucket||(d.chat&&chatGroups.get(d.chat));
    if(space&&mode!=="대화"){
      if(!bySpace.has(space))bySpace.set(space,[]);
      bySpace.get(space)!.push(d);
    }
    const key=d.pinned?"pinned":(d.chat&&chatGroups.get(d.chat))||d.bucket||"recent";
    if(!d.pinned&&d.chat){
      if(!byChat.has(d.chat))byChat.set(d.chat,[]);
      byChat.get(d.chat)!.push(d);
    }
    if(mode==="대화" || (mode==="전체"&&!d.pinned&&d.chat&&chatGroups.has(d.chat)))continue;
    if(key==="recent"&&d.recent===false)continue;
    if(!byGroup.has(key))byGroup.set(key,[]);
    byGroup.get(key)!.push(d);
  }
  const filesFor=(key:string)=>byGroup.get(key)??[];
  const pinnedDocs=filesFor("pinned"), pinnedChats=mode==="문서"?[]:rows("pinned");
  const visibleProjects=projects.filter(f=>mode==="전체"||(mode==="문서"?bySpace.has(f.id):
    rows(f.id).length||p.navigation.populatedCollapsed?.includes(f.id)));
  const folders=new Map(projects.map(f=>[f.id,f]));
  const shown=new Set(visibleProjects.map(f=>f.id));
  for(const f of visibleProjects){
    let ancestor=f.parent;
    while(ancestor&&!shown.has(ancestor)){shown.add(ancestor);ancestor=folders.get(ancestor)?.parent;}
  }
  const branches=new Map<string,Project[]>();
  for(const f of projects)if(shown.has(f.id)){
    const key=f.parent??"";
    if(!branches.has(key))branches.set(key,[]);
    branches.get(key)!.push(f);
  }
  function documentRow(d:RecentDocument,nested=false){
    return <div key={d.key} className={"thread-item recent-file"+(nested?" nested-file":"")}>
      <button className="chat-row" disabled={p.navigationBlocked} title={d.name} onClick={()=>p.visit(d)}>
        <Icon name="file" size={16}/><span>{d.name}</span>
        {d.team&&<span className="shared-mark" aria-label="공동편집" title="공동편집"><Icon name="people" size={15}/></span>}
      </button>
      <button className="icon-btn row-pin" disabled={p.blocked} aria-pressed={d.pinned}
        aria-label={d.name+(d.pinned?" 고정 해제":" 고정")} onClick={()=>p.visit(d,!d.pinned)}><Icon name="pin" size={16}/></button>
    </div>;
  }
  function row(c:Chat){
    const files=mode==="전체"?byChat.get(c.id)??[]:[];
    const open=expanded.has(c.id);
    return <Fragment key={c.id}>{chatRow(c)}
      {files.slice(0,open?files.length:3).map(d=>documentRow(d,true))}
      {files.length>3&&<button className="nested-more" aria-expanded={open}
        onClick={()=>expand(prev=>{
          const next=new Set(prev);
          if(open)next.delete(c.id);else next.add(c.id);
          return next;
        })}>{open?"문서 접기":"문서 "+(files.length-3)+"개 더 보기"}<Icon name={open?"up":"down"} size={13}/></button>}
    </Fragment>;
  }
  function recentRows(){
    const chats=rows("recent");
    const standalone=filesFor("recent");
    if(mode==="문서")return <div className="document-history">
      {history.slice(0,limit).map(d=>documentRow(d))}
      {hasMore&&<button className="thread-hint" disabled={page?.status==="loading"} onClick={()=>void moreDocuments()}>
        {page?.status==="loading"?"불러오는 중…":page?.status==="error"?"다시 불러오기":"최근 문서 더 보기"}
      </button>}
    </div>;
    if(mode==="대화"||!standalone.length)return chats.length?chats.map(row):<div className="thread-hint" data-group="recent">최근 대화가 없습니다</div>;
    // Preserve the user's manual chat order while inserting independent files.
    const result:React.ReactNode[]=[];
    let i=0;
    for(const c of chats){
      while(i<standalone.length&&standalone[i].touched>=(c.updated??0)*1000)result.push(documentRow(standalone[i++]));
      result.push(row(c));
    }
    return result.concat(standalone.slice(i).map(d=>documentRow(d)));
  }
  function chatRow(c:Chat){
    const draft=p.draftLabels.get(c.id);
    const title=draft && c.title==="새 대화" ? draft : c.title;
    const item={id:c.id,project:false};
    const project=c.pinned && projects.find(f=>f.id===c.project);
    return <div key={c.id} className="thread-item" data-anchor={c.id} data-group={group(c)} {...dnd.row(item)}>
      <button className="chat-row" disabled={p.navigationBlocked} aria-current={c.id===p.visible?"page":undefined}
        aria-label={draft?title+" · 작성 중인 질문 열기":c.title==="새 대화"?"새 대화 열기 · "+(c.updated?chatTime(c.updated)+" · ":"")+(p.list.indexOf(c)+1)+"번째"+(c.head_status==="running"?" 작성 중":""):undefined}
        title={project?project.title+" · "+title:title} onClick={()=>p.load(c)}>
        {p.documents?<Icon name="chat" size={16}/>:!hosted && c.pinned && <Icon name="pin" size={15}/>}<span>{title}</span>
        {draft ? <small>질문 작성 중</small> : c.head_status === "running" && <small>작성 중</small>}
      </button>
      {hosted && <button className="icon-btn row-pin" aria-pressed={!!c.pinned}
        aria-label={c.title+(c.pinned?" 고정 해제":" 고정")} title={c.pinned?"고정 해제":"고정 목록으로 이동"}
        disabled={p.blocked} onClick={()=>change(c.pinned?{action:"unpin",id:c.id}:{action:"move",id:c.id,to:"pinned"})}>
        <Icon name="pin" size={16}/></button>}
      <button className="icon-btn row-more" aria-label={c.title+" 메뉴"} disabled={p.blocked} title="대화 관리"
        aria-expanded={menu?.type==="chat" && menu.row.id===c.id} {...dnd.handle(item)}
        onClick={e=>option(e,{type:"chat",anchor:e.currentTarget,row:c})}><Icon name="dots" size={17}/></button>
    </div>;
  }
  function nextPage(key:string){
    return p.navigation.more?.includes(key) && <button className="thread-hint" data-more-chats onClick={p.more}>
      대화 더 보기</button>;
  }
  const [allItems,setAllItems]=useListGroups(mode);
  function project(f:Project):React.ReactNode{
    const item={id:f.id,project:true};
    const children=rows(f.id);
    const files=bySpace.get(f.id)??[];
    const items=[
      ...files.map(d=>({time:d.touched,pinned:!!d.pinned,render:()=>documentRow(d)})),
      ...(mode==="문서"?[]:children).map(c=>({time:(c.updated??0)*1000,pinned:false,render:()=>chatRow(c)}))
    ].sort((a,b)=>Number(b.pinned)-Number(a.pinned)||b.time-a.time);
    const more=mode!=="문서"&&p.navigation.more?.includes(f.id);
    const expandable=items.length||branches.has(f.id)||more||(mode!=="문서"&&p.navigation.populatedCollapsed?.includes(f.id));
    const full=allItems.has(f.id);
    return <div key={f.id} className="project">
      <div className="thread-item section-title" data-folder={f.id} data-group={f.id} {...dnd.row(item)}>
        {expandable?<button className="icon-btn space-fold" aria-label={f.title+(f.collapsed?" 펼치기":" 접기")} aria-expanded={!f.collapsed} disabled={p.blocked}
          onClick={()=>change({action:"collapseProject",id:f.id,collapsed:!f.collapsed})}>
          <Icon name="folder" size={16}/><Icon name={f.collapsed?"right":"down"} size={14}/>
        </button>:<span className="space-fold"><Icon name="folder" size={16}/></span>}
        <button className="chat-row" aria-current={f.space&&f.space===p.activeSpace?"page":undefined} title={f.title} disabled={p.blocked} onClick={()=>f.space?p.openSpace(f.space):p.start(f)}>
          <span>{f.title}</span>
        </button>
        <button className="icon-btn row-more" title="업무공간 관리" aria-label={f.title+" 업무공간 메뉴"}
          aria-expanded={menu?.type==="project"&&menu.row.id===f.id} disabled={p.blocked} {...dnd.handle(item)}
          onClick={e=>option(e,{type:"project",anchor:e.currentTarget,row:f})}><Icon name="dots" size={17}/></button>
      </div>
      {!f.collapsed && <div className="section-threads" data-group={f.id}>
        {branches.get(f.id)?.map(project)}
        {items.slice(0,full?items.length:3).map(item=>item.render())}
        {items.length>3&&<button className="nested-more" aria-expanded={full} onClick={()=>setAllItems(old=>{
          const next=new Set(old);if(!next.delete(f.id))next.add(f.id);return next;
        })}>{full?"간략히 보기":"더 보기"}</button>}
        {more&&(full||items.length<=3)&&nextPage(f.id)}
      </div>}
    </div>;
  }
  function actions(m:Menu){
    if(m.type==="account")return <>
      {!p.demo.enabled && <>
        {p.demo.email && <p className="account-email">{p.demo.email}</p>}
        {hosted&&p.demo.emailLogin&&p.demo.verified===false&&!p.demo.localId&&<p className="account-email">시험 계정에서는 로그인 기기를 관리할 수 없습니다.</p>}
        <button onClick={()=>{m.anchor.focus({preventScroll:true});p.settings("memories");}}><Icon name="personalize"/>개인화</button>
        {p.trash&&<button onClick={()=>{m.anchor.focus({preventScroll:true});popup(null);p.trash?.();}}><Icon name="trash"/>휴지통</button>}
        <hr/>
      </>}
      <button onClick={p.theme}><Icon name="panel"/>화면 테마<small>{p.dark?"밝게 변경":"어둡게 변경"}</small></button>
      {hosted&&p.demo.emailLogin&&p.demo.verified&&<button onClick={()=>{popup(null);manager("devices");}}><Icon name="lock"/>로그인 기기</button>}
      {hosted&&p.demo.manageAccounts&&<button onClick={()=>{popup(null);manager("members");}}><Icon name="user"/>회원 관리</button>}
      {hosted&&p.demo.operations&&<a href="/work/ops" target="_blank" rel="noreferrer"><Icon name="report"/>운영 현황</a>}
      {hosted&&<a href="/about/" target="_blank" rel="noreferrer"><Icon name="external"/>서비스 소개</a>}
      {!p.demo.enabled&&<><hr/><button disabled={p.blocked} onClick={p.logout}><Icon name="logout"/>로그아웃</button></>}
    </>;
    if(m.type==="project"){
      const row=m.row;
      return <>
        <button onClick={()=>p.start(row)}><Icon name="compose"/>업무공간에서 새 대화</button>
        <button onClick={()=>edit({type:"renameProject",row})}><Icon name="pen"/>이름 변경</button>
        {manual.includes(row.id)&&<button onClick={()=>change({action:"resetOrder",id:row.id})}><Icon name="clock"/>최신순으로 복원</button>}
        <hr/><button className="danger" onClick={()=>edit({type:"deleteProject",row})}><Icon name="trash"/>업무공간 삭제</button>
      </>;
    }
    const row=m.row;
    return <>
      {hosted&&<>
        <button onClick={()=>change(row.pinned?{action:"unpin",id:row.id}:{action:"move",id:row.id,to:"pinned"})}>
          <Icon name="pin"/>{row.pinned?"고정 해제":"고정하기"}</button>
        <button onClick={()=>edit({type:"rename",row})}><Icon name="pen"/>이름 변경</button>
        <button onClick={()=>edit({type:"move",row})}><Icon name="folder"/>업무공간으로 이동</button>
        <hr/>
      </>}
      <button className="danger" onClick={()=>p.remove(row)}><Icon name="trash"/>대화 삭제</button>
      {row.head && !!row.updated && <div className="last-message">마지막 메시지
        <time dateTime={new Date(row.updated*1000).toISOString()}>
          {chatTime(row.updated)}
        </time>
      </div>}
    </>;
  }
  const examples=p.demo.archive?p.archive??[]:p.demo.examples;
  return <aside id="chat-sidebar" ref={aside} aria-label="사이드바" onKeyDown={e=>{
    if(e.target instanceof Element && e.target.closest("dialog"))return;
    if(e.key==="Escape"&&p.mobile&&!menu)p.close();
    if(e.key!=="Tab"||!p.mobile||!aside.current)return;
    const nodes=Array.from(aside.current.querySelectorAll<HTMLElement>("button:enabled,input,summary,a[href]"))
      .filter(el=>el.getClientRects().length);
    if(e.shiftKey&&document.activeElement===nodes[0]){e.preventDefault();nodes.at(-1)?.focus();}
    else if(!e.shiftKey&&document.activeElement===nodes.at(-1)){e.preventDefault();nodes[0]?.focus();}
  }}>
    <header className="side-head">
      <button type="button" className="wordmark" title="초기 화면" disabled={p.navigationBlocked} onClick={()=>p.start()}><Brand size={27}/>{SERVICE_NAME}</button>
      <button className="icon-btn" aria-label="대화 목록 닫기" title="대화 목록 닫기" onClick={p.close}>
        <Icon name={p.mobile?"cross":"panel"}/></button>
    </header>
    <div className="side-actions">
      <button className="new-chat side-item" disabled={p.navigationBlocked} onClick={()=>p.start()} aria-label="새 대화 시작">
        <Icon name="compose" size={18}/>새 대화</button>
      <button className="icon-btn search-trigger" title={"대화 검색 ("+shortcut+" K)"} aria-label="대화 검색" onClick={p.search}>
        <Icon name="search" size={19}/></button>
    </div>
    {!hosted && p.demo.archive && <button className="side-item" disabled={p.blocked} onClick={p.archive?p.lock:p.unlock}>
      <Icon name="lock"/>{p.archive?"대화 목록 잠그기":"대화 보관함"}</button>}
    {!p.demo.enabled && <div className="side-library">
      {p.market&&<button className="side-item" disabled={p.blocked} onClick={p.market}>
        <Icon name="panel" size={18}/>업무도구</button>}
      {p.coauthor&&<button className="side-item" disabled={p.blocked} onClick={p.coauthor}>
        <Icon name="people" size={18}/>함께 쓰기</button>}
      {p.works&&<button className="side-item" disabled={p.blocked} onClick={p.works}>
        <Icon name="mail" size={18}/>네이버웍스</button>}
      {p.collections&&<button className="side-item" disabled={p.blocked} onClick={p.collections}>
        <Icon name="report" size={18}/>자료 취합</button>}
      {p.weekly&&<button className="side-item weekly-shortcut" disabled={p.blocked} onClick={p.weekly}
        title="이번 주 할 일"><Icon name="clock" size={18}/>주간업무보고</button>}
      <div className="team-entry">
        <button className="side-item library-trigger" onClick={()=>p.settings("library")}><Icon name="folder" size={18}/>업무공간</button>
        <span className="team-sr" role="status" aria-atomic="true">대기 중인 공유 초대 {p.invitations}건</span>
        {p.invitations>0&&<button className="team-badge" aria-label={`공유 초대 ${p.invitations}건 보기`}
          onClick={()=>p.settings("library",true)}>초대 {p.invitations}</button>}
      </div>
    </div>}
    {p.documents&&<div className="recent-switch" role="group" aria-label="목록 필터">
      {["전체","대화","문서"].map(k=><button key={k} aria-pressed={mode===k}
        onClick={()=>{
          if(listNav.current)offsets.current.set(mode,listNav.current.scrollTop);
          show(k);
        }}>{k}</button>)}
    </div>}
    <nav ref={listNav} aria-label="대화 목록" aria-busy={p.listBusy} {...dnd.container} onScroll={e=>{
      const nav=e.currentTarget;
      offsets.current.set(mode,nav.scrollTop);
      if(mode==="문서"){
        if(!folded.has("recent")&&page?.status!=="error"&&nav.scrollTop>0&&
          nav.scrollHeight-nav.scrollTop-nav.clientHeight<60)void moreDocuments();
        return;
      }
      if(!p.navigation.more?.length || p.listError)return;
      const bounds=nav.getBoundingClientRect();
      for(const end of Array.from(nav.querySelectorAll<HTMLElement>("[data-more-chats]"))){
        const box=end.getBoundingClientRect();
        if(box.top<bounds.bottom+100 && box.bottom>bounds.top){p.more();break;}
      }
    }}>
      {p.listError && <p role="alert" className="thread-hint">{p.listError}</p>}
      {!hosted && !!examples.length && <><h2>예시 대화</h2>{examples.map(c=>
        <button className="chat-row" key={c.id} onClick={()=>p.show(c)}><span>{exampleTitle(c)}</span></button>)}</>}
      {p.listState==="loading"?<p className="thread-hint" role="status">대화 목록을 불러오는 중…</p>:
        p.listState==="failed"? <button className="thread-hint" onClick={p.reload}>대화 목록 다시 불러오기</button>:<>
      {hosted && <>
        {(mode==="전체"||!!pinnedDocs.length||!!pinnedChats.length)&&<>
          {title("pinned",p.documents?"고정됨":"고정한 대화")}
          {!folded.has("pinned") && (pinnedChats.length||pinnedDocs.length ? <>{pinnedDocs.map(d=>documentRow(d))}{pinnedChats.map(row)}{mode!=="문서"&&nextPage("pinned")}</> :
            <div className="thread-hint" data-group="pinned">대화나 문서 옆의 핀을 눌러 고정하세요</div>)}
        </>}
        {(mode==="전체"||!!visibleProjects.length)&&<>
        <div className="section-title">
          <button aria-expanded={!folded.has("sections")} onClick={()=>toggle("sections")}>
            내 업무공간<Icon name={folded.has("sections")?"right":"down"} size={13}/>
          </button>
          <button className="icon-btn" title="새 업무공간" aria-label="새 업무공간" disabled={p.blocked}
            onClick={()=>{show("전체");reveal("sections");edit({type:"addProject"});}}><Icon name="plus" size={17}/></button>
        </div>
        {!folded.has("sections")&&branches.get("")?.map(project)}
        </>}
      </>}
      {mode==="전체"||(mode==="문서"?history.length:rows("recent").length)?<>
      {title("recent","최근")}
      {!folded.has("recent") && <>
        {recentRows()}{mode!=="문서"&&nextPage("recent")}
      </>}
      </>:!visibleProjects.length&&!pinnedDocs.length&&!pinnedChats.length&&
        <div className="thread-hint">{mode==="문서"?"표시할 문서가 없습니다":"표시할 대화가 없습니다"}</div>}
      </>}
    </nav>
    <footer className="side-foot">
      <button className="identity" aria-expanded={menu?.type==="account"}
        onClick={e=>option(e,{type:"account",anchor:e.currentTarget})}>
        <Avatar name={p.demo.name||""}/>
        <span title={p.demo.name||undefined}>{p.demo.enabled?"체험 사용자":p.demo.name||(p.demo.email?"내 계정":p.me?.org||"내 대화")}</span><Icon name="dots" size={18}/>
      </button>
    </footer>
    {menu && <Popover label={menu.type==="account"?"내 대화 메뉴":"목록 관리"} anchor={menu.anchor} close={()=>popup(null)}>
      {actions(menu)}
    </Popover>}
    {manage&&<AccountManager operations={p.demo.operations} workspace={p.demo.workspace!} admin={manage==="members"} close={()=>manager(null)}/>}
    {form && <Modal key={form.type} variant="organize" title={form.type==="move"?"업무공간으로 이동":form.type==="addProject"?
      "새 업무공간":form.type==="deleteProject"?"업무공간 삭제":"이름 변경"} close={()=>edit(null)}>
      <div className="panel-body">
        {form.type==="move"?<>
          <p>‘{form.row.title}’ · 현재 위치 {projects.find(f=>f.id===form.row.project)?.title??"최근"}</p>
          <p>이동할 업무공간을 선택하세요. 이동 후 입력창에서 자료 검색 범위를 확인하세요. 기존 첨부파일은 이동하지 않습니다.</p>
          {form.row.pinned&&<p>이동하면 상단 고정이 해제됩니다.</p>}
          {projects.map(f=><button className="move-to" key={f.id} disabled={f.id===form.row.project && !form.row.pinned}
            onClick={()=>change({action:"move",id:form.row.id,to:f.id})}><Icon name="folder"/>{f.title}</button>)}
          <button className="move-to" onClick={()=>edit({type:"addProject",chatId:form.row.id})}>
            <Icon name="plus"/>새 업무공간 만들기</button>
          {(form.row.project||form.row.pinned)&&<button className="move-to" onClick={()=>change({action:"move",id:form.row.id,to:"recent"})}>
            <Icon name="clock"/>최근으로 이동</button>}
        </>:form.type==="deleteProject"?<>
          <p>‘{form.row.title}’ 업무공간을 삭제할까요? 파일이나 하위 공간이 있는 경우 삭제되지 않습니다. 대화는 유지됩니다.</p>
          <div className="organize-actions"><button className="secondary" onClick={()=>edit(null)}>취소</button>
            <button className="primary" onClick={()=>change({action:"deleteProject",id:form.row.id})}>삭제</button></div>
        </>:<form onSubmit={e=>{
          e.preventDefault();
          const title=(e.currentTarget.elements.namedItem("title") as HTMLInputElement).value.trim();
          if(!title || form.type==="move" || form.type==="deleteProject")return;
          if(form.type==="addProject")change({action:form.type,id:form.chatId,title});
          else change({action:form.type,id:form.row.id,title});
        }}>
          <label>{form.type==="rename"?"대화 이름":"업무공간 이름"}
            <input maxLength={form.type==="rename"?undefined:200} data-initial-focus name="title" onInvalid={e=>e.currentTarget.setCustomValidity("공백 외에 한 글자 이상 입력해 주세요.")} onInput={e=>e.currentTarget.setCustomValidity("")} autoComplete="off" required pattern=".*\S.*" placeholder={form.type==="rename"?"대화 이름":"업무공간 이름"}
              defaultValue={form.type==="addProject"?"":form.row.title} onFocus={e=>e.target.select()}/></label>
          {form.type==="addProject"&&<p>대화와 파일을 함께 정리합니다. 기존 대화의 검색 범위와 공유 권한은 유지됩니다.</p>}
          <div className="organize-actions"><button className="secondary" type="button" onClick={()=>edit(null)}>취소</button>
            <button className="primary" type="submit">{form.type==="addProject"?(form.chatId?"만들고 이동":"만들기"):"저장"}</button></div>
        </form>}
      </div>
    </Modal>}
  </aside>;
});
