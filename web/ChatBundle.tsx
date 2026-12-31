import {useEffect,useMemo,useRef,useState} from "react";
import type {composerDrafts} from "./composerDraft";
import {Icon,useAction} from "./ui";
import {Badge,identity,labels} from "./ToolBundle";
import type {ToolActionItem} from "./ToolMarket";
import "./chatBundle.css";

// Per-account, per-tab navigation only. Never persist a catalog, grants or tools to execute.
export function useChatBundle(store:ReturnType<typeof composerDrafts>,chat:string){
  const [local,set]=useState(()=>({store,keys:new Map<string,string>()}));
  const current=useMemo(()=>local.store===store?local.keys.get(chat):undefined,[local,store,chat]);
  const link=useMemo(()=>current??store.read("bundle/"+chat),[current,store,chat]);
  function write(id:string,value:string){
    store.write("bundle/"+id,value);
    set(prev=>({store,keys:new Map(prev.store===store?prev.keys:[]).set(id,value)}));
  }
  // An @ supplied by the author stays literal, even while editing the rest.
  const literal=link.startsWith("@");
  const id=literal?link.slice(1):link;
  return {id,literal,
    begin:(bundle="",question="")=>write("",(question.startsWith("@")?"@":"")+bundle),
    edited:(value:string)=>{if(literal&&!value.startsWith("@"))write(chat,id);},
    detach:()=>write(chat,literal?"@":""),
    forget:(key:string)=>write(key,""),
    bind:(key:string,sent:boolean)=>{
      if(!chat&&link&&key){
        write(key,sent?id:link);
        write("","");
      }
    }
  };
}

type Tool=ToolActionItem&{name:string;installed:boolean;requiresLogin?:boolean};
type Shortcuts={version:string;name:string;tools:Tool[];unavailable:number};
type Props={
  account:string;workspace:string;model:string;bundle:string;
  disabled:boolean;paused:boolean;skills:boolean;selected?:string;
  use:(tool:Tool)=>void;details:(plugin?:string)=>void;close:()=>void;
};

export function ChatBundle({account,workspace,model,bundle,disabled,paused,skills,selected,use,details,close}:Props){
  const [data,load]=useState<Shortcuts>();
  const [notice,tell]=useState("");
  const [pending,wait]=useState(false);
  const running=useRef<AbortController|null>(null);
  const activate=useAction((tool:Tool)=>{
    if(disabled||paused||(tool.kind==="skill"&&!skills))return;
    if(tool.kind==="plugin"&&!tool.installed)details(tool.id);
    else use(tool);
  });
  const refresh=useAction(async(pick?:Tool)=>{
    if(paused||(running.current&&!pick))return;
    running.current?.abort();
    const request=new AbortController();
    running.current=request;
    if(pick)wait(true);
    try{
      const response=await fetch("/work/connectors",{method:"POST",cache:"no-store",redirect:"error",
        signal:request.signal,headers:{"X-Galpi-Workspace":account,"Content-Type":"application/json"},
        body:JSON.stringify({action:"market.shortcuts",id:bundle,model,workspace})});
      if(!response.ok)throw Error();
      const latest:Shortcuts=await response.json();
      if(request.signal.aborted)return;
      load(latest);tell("");
      if(pick){
        const tool=latest.tools.find(t=>identity(t)===identity(pick));
        if(!tool||latest.version!==data?.version||tool.version!==pick.version||
          tool.installed!==pick.installed||tool.requiresLogin!==pick.requiresLogin){
          tell("구성이나 이용 조건이 바뀌었습니다. 다시 선택하세요.");return;
        }
        activate(tool);
      }
    }catch{
      if(!request.signal.aborted){load(undefined);tell("묶음을 열 수 없습니다. 연결과 권한을 확인하세요.");}
    }finally{
      if(running.current===request){running.current=null;wait(false);}
    }
  });
  useEffect(()=>{
    if(paused)return;
    const check=()=>{if(!document.hidden)void refresh();};
    void refresh();
    window.addEventListener("focus",check);
    document.addEventListener("visibilitychange",check);
    return ()=>{
      running.current?.abort();running.current=null;
      window.removeEventListener("focus",check);
      document.removeEventListener("visibilitychange",check);
    };
  },[refresh,paused]);
  return <section className="chat-bundle" aria-label="묶음 바로가기">
    <div className="cb-top">
      {data?<button type="button" className="cb-name" aria-label="묶음 상세 보기" disabled={disabled||pending} onClick={()=>details()}>
        <Icon name="folder" size={16}/><strong>{data.name}</strong><Icon name="right" size={14}/>
      </button>:!notice&&<small role="status">묶음 확인 중…</small>}
      {data&&!!data.unavailable&&<small>이용 불가 {data.unavailable}개</small>}
      <button type="button" className="icon-btn" aria-label="묶음 바로가기 닫기" title="이 대화에서 바로가기만 닫기" onClick={close}>
        <Icon name="cross" size={16}/>
      </button>
    </div>
    {notice&&<div role="alert">{notice} {!data&&<button type="button" onClick={()=>void refresh()}>다시 확인</button>}</div>}
    {data&&!data.tools.length&&<small>현재 계정과 모델에서 사용할 수 있는 구성 도구가 없습니다.</small>}
    {!!data?.tools.length&&<div className="cb-tools">
      {data.tools.map(tool=>{
        const applied=tool.kind==="skill"&&selected===tool.id;
        const action=tool.kind==="skill"?applied?"적용 중":skills?"적용":"현재 적용 불가":
          tool.kind==="plugin"?!tool.installed?"설치":tool.requiresLogin?"로그인 후 실행":"실행":"조회";
        const hint=labels[tool.kind]+" "+action;
        return <button type="button" key={identity(tool)} aria-label={tool.name} aria-description={hint}
          disabled={disabled||pending||applied||tool.kind==="skill"&&!skills} title={tool.name+" · "+hint}
          onClick={()=>void refresh(tool)}>
          <Badge kind={tool.kind} name={tool.name}/><span>{tool.name}</span><small>{action}</small>
        </button>;
      })}
    </div>}
  </section>;
}
