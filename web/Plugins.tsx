import {useState, useEffect, useRef, type KeyboardEvent,type Dispatch,type SetStateAction} from "react";
import {Icon, useAction} from "./ui";
import {PluginLibrary, type PluginItem, type LibraryEntry} from "./PluginLibrary";
import {pluginRequest,usePluginLaunch,type PluginTicket} from "./PluginService";
import {PluginBridge,type PluginContext} from "./PluginBridge";
import {flushPluginWork} from "./pluginAccount";
import "./plugins.css";

const expiredNotice="실행 시간이 지났거나 접근 권한이 바뀌었습니다. + 메뉴나 @이름으로 다시 여세요. 계정에 저장한 작업은 내 저장 데이터에서 확인할 수 있습니다.";
type Running=PluginTicket & {item:PluginItem;binding:string};
function release(account:string,run:string) {
  void flushPluginWork(run).then(()=>pluginRequest(account,{action:"release",run})).catch(()=>{});
}

// A pending Onedit review needs its original grant until approval or dismissal.
export function usePluginTickets(account:string,active?:string,review?:string) {
  const issued=useRef<{account:string;tickets:Set<string>}>({account,tickets:new Set()});
  useEffect(()=>{
    const tickets=new Set<string>();
    if(active)tickets.add(active);
    if(review)tickets.add(review);
    const previous=issued.current;
    for(const ticket of previous.tickets){
      if(account!==previous.account || !tickets.has(ticket))release(previous.account,ticket);
    }
    issued.current={account,tickets};
  },[account,active,review]);
}

export function usePlugins(account:string, binding:string, text:string, setText:(t:string)=>void, fail:Dispatch<SetStateAction<string>>,literal=false) {
  const [library,open]=useState<boolean|LibraryEntry>(false);
  const [running,setRunning]=useState<Running>();
  const connection=usePluginLaunch(account,binding);
  const [dismissed,hide]=useState("");
  const [items,setItems]=useState<PluginItem[]>();
  const [index,move]=useState(0);
  const [epoch,refresh]=useState(0);
  const [pending,start]=useState(false);
  const generation=useRef(0);
  const shortcuts=useRef<HTMLDivElement>(null);
  const latestText=useAction(()=>text);
  const active=account && running?.binding===binding ? running : undefined;
  useEffect(()=>{
    generation.current++;
    setRunning(prev=>prev?.binding===binding?prev:undefined); open(false); start(false); hide("");
  },[binding,account]);

  const expired=useAction((run:string)=>{
    if(active?.run!==run)return;
    setRunning(prev=>prev?.run===run?undefined:prev);
    if(!library)fail(expiredNotice);
  });
  useEffect(()=>{
    if(!active)return;
    let cancelled=false,checking=false;
    async function check(){
      if(cancelled||checking||!active||document.hidden)return;
      checking=true;
      try {
        const valid=await pluginRequest<boolean>(account,{action:"check",run:active.run});
        if(valid!==true&&!cancelled)expired(active.run);
      } catch { /* A transient network failure is retried. All capabilities are checked server-side. */ }
      finally { checking=false; }
    }
    void check();
    const timer=window.setInterval(check,20000);
    document.addEventListener("visibilitychange",check);
    window.addEventListener("focus",check);
    return ()=>{
      cancelled=true;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange",check);
      window.removeEventListener("focus",check);
    };
  },[account,active,epoch,library,expired]);

  const matching=!!account && !literal && /^@[^\n]{0,100}$/.test(text) && dismissed!==text;
  const term=text.slice(1).trim().toLocaleLowerCase();
  useEffect(()=>{
    let current=true;
    setItems(undefined);
    if(matching) pluginRequest<{items:PluginItem[]}>(account,{action:"list"}).then(data=>{
      if(current) setItems(data.items.filter(p=>p.installed));
    }).catch(()=>{if(current) setItems([]);});
    return ()=>{current=false;};
  },[account,matching,epoch]);
  useEffect(()=>{move(0); if(!text.startsWith("@"))hide("");},[text]);
  const choices=items?.filter(p=>p.name.toLocaleLowerCase().includes(term))
    .sort((a,b)=>Number(b.name.toLocaleLowerCase()===term)-Number(a.name.toLocaleLowerCase()===term)).slice(0,6);
  useEffect(()=>{
    shortcuts.current?.querySelector("[aria-current=true]")?.scrollIntoView({block:"nearest"});
  },[index,matching,items]);
  function close(){
    generation.current++;
    setRunning(undefined); start(false); open(false);
  }
  async function launch(item:PluginItem) {
    if(!account||pending)return;
    const current=++generation.current;
    open(false); start(true);
    fail(prev=>prev===expiredNotice?"":prev);
    try {
      const result=await connection.launch({action:"run",id:item.id,version:item.version});
      if(!result)return;
      if(current!==generation.current){release(account,result.run);return;}
      if(matching&&latestText()===text)setText("");
      setRunning({...result,binding,item});
    } catch(e) {
      if(current===generation.current)fail(e instanceof Error?e.message:"앱을 열지 못했습니다.");
    } finally {if(current===generation.current)start(false);}
  }
  async function market(action:"manage"|"register"|"preview"|"add"|"run",id?:string,version?:string|number,permissions?:string[]){
    if(!account||pending)return;
    const number=Number(version);
    if(action!=="add"&&action!=="run"){
      open({action,id,version:number});
      return;
    }
    const current=++generation.current;
    start(true);
    try{
      // Resolve against the same library used by @ and the + menu. Consent
      // applies to the immutable version and exact permission set shown.
      const response=await pluginRequest<{items:PluginItem[]}>(account,action==="add"?
        {action:"add",id,version:number,permissions}:{action:"list"});
      if(current!==generation.current)return;
      const item=response.items.find(app=>app.id===id&&app.installed&&app.version===number);
      if(!item)throw Error("플러그인 버전이나 이용 대상이 변경됐습니다. 다시 확인하세요.");
      if(action==="run")return await launch(item);
      refresh(v=>v+1);
      open({action:"added",id,version:number});
    }catch(e){
      if(current===generation.current)fail(e instanceof Error?e.message:"플러그인을 사용할 수 없습니다.");
    }finally{if(current===generation.current)start(false);}
  }
  function select(){
    if(!matching)return false;
    if(choices?.[index])void launch(choices[index]);
    else if(items)open(true);
    return true;
  }
  function key(e:KeyboardEvent) {
    if(!matching)return false;
    if(e.key==="Escape")hide(text);
    else if(e.key==="Enter"&&!e.shiftKey)select();
    else if(choices?.length && ["ArrowUp","ArrowDown"].includes(e.key))
      move((index+choices.length+(e.key==="ArrowDown"?1:-1))%choices.length);
    else return false;
    e.preventDefault();return true;
  }
  // Only the local empty draft becoming its own Onedit chat may keep a running frame.
  function bindDocument(next:string) {
    setRunning(prev=>prev?.binding===binding?{...prev,binding:next}:prev);
  }
  return {key,select,close,expired,market,bindDocument,open:()=>open(true),active,pending,
    dialog:connection.dialog||(account && library && <PluginLibrary account={account} entry={library===true?undefined:library} close={()=>open(false)} launch={launch}
      changed={()=>refresh(v=>v+1)}/>),
    menu:matching && !library && <div ref={shortcuts} className="plugin-shortcuts" aria-label="플러그인 바로 실행">
      <small>내 플러그인</small>
      {choices?.map((item,i)=><button type="button" key={item.id} aria-current={index===i}
        onClick={()=>launch(item)}><Icon name="panel" size={18}/><strong>{item.name}</strong>
        <small>{item.author} · v{item.version}</small></button>)}
      {!choices?.length && <span>{items?"일치하는 플러그인이 없습니다.":"플러그인을 찾고 있습니다."}</span>}
      <button type="button" onClick={()=>open(true)}><Icon name="search" size={17}/>플러그인 찾아보기</button>
    </div>,
  };
}

export function PluginCard({app,close,context,expired}:{app:Running;close:()=>void;context:PluginContext;expired:(run:string)=>void}) {
  const [size,setSize]=useState<"inline"|"wide"|"full">("inline");
  const card=useRef<HTMLElement>(null);
  useEffect(()=>{
    card.current?.scrollIntoView({block:"nearest"});
    function escape(e:globalThis.KeyboardEvent){if(e.key==="Escape")setSize("inline");}
    window.addEventListener("keydown",escape);
    return ()=>window.removeEventListener("keydown",escape);
  },[]);
  return <section ref={card} aria-label={app.item.name+" 플러그인"} className={"plugin-card plugin-"+size}>
    <div className="plugin-toolbar">
      <span className="plugin-brand"><Icon name="panel" size={18}/></span>
      <strong>{app.item.name}</strong><small>v{app.item.version}</small>
      {size!=="inline" && <button className="icon-btn" onClick={()=>setSize("inline")} aria-label="대화로 축소" title="대화로 축소"><Icon name="collapse"/></button>}
      {size!=="wide" && <button className="icon-btn" onClick={()=>setSize("wide")} aria-label="앱 확대" title="확대"><Icon name="expand"/></button>}
      <button className="icon-btn" onClick={()=>setSize(size==="full"?"inline":"full")} aria-label={size==="full"?"전체화면 종료":"앱 전체화면"} title="전체화면">
        <svg width="20" height="20" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7"><rect x="3" y="5" width="18" height="14" rx="2"/></svg>
      </button>
      <button className="icon-btn" aria-label="플러그인 닫기" title="닫기" onClick={close}><Icon name="cross"/></button>
    </div>
    <PluginBridge {...app} context={context} expired={()=>expired(app.run)} collapse={()=>setSize("inline")}/>
  </section>;
}
