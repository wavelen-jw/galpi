import {useLayoutEffect, useMemo, useRef, useState, type ComponentProps, type Dispatch, type SetStateAction} from "react";
import {AutoChatSettings, useAutoSources, type SourceGroup} from "./AutoSources";
import {ChatBundle, useChatBundle} from "./ChatBundle";
import {ConnectorPicks, ConnectorSources, type ConnectorPick} from "./ConnectorSources";
import {usePlugins, usePluginTickets} from "./Plugins";
import {ToolMarket} from "./ToolMarket";
import {marketSkill} from "./WritingSkills";
import {Icon, useAction} from "./ui";
import {explain} from "./onedit";
import {OFFLINE_MODEL} from "./turnStream";
import type {useDocuments} from "./documents";
import type {Demo} from "./chatTypes";

type Market = ComponentProps<typeof ToolMarket>;
type Options = {
  demo: Demo|null;
  workspace: string;
  chat?: string;
  model: string;
  showInstalled:boolean;
  canConsult: boolean;
  mergeBlock:string;
  canPickSkill: boolean;
  blocked: boolean;
  store: Parameters<typeof useChatBundle>[0];
  bundleChat: string;
  input: string;
  setInput: (text:string)=>void;
  fail: Dispatch<SetStateAction<string>>;
  work: Pick<ReturnType<typeof useDocuments>,"auth"|"editor"|"writing"|"choose"|"compose">;
  start: Market["start"];
  upload: (file:File)=>void;
  removedSkill: ()=>void;
  mobile:boolean;
  openLibrary: ()=>void;
  openCollections?: Market["collections"];
};

// A plugin can follow a new conversation when opening a document. Connector
// selections are short-lived grants and must never follow it or enter drafts.
export function useChatTools({demo,workspace,chat,model,canConsult,showInstalled,mergeBlock,canPickSkill,blocked,store,bundleChat,
  input,setInput,fail,work,start,upload,removedSkill,openLibrary,openCollections,mobile}:Options) {
  const account=demo?.workspace??"";
  const bindingFor=(id?:string)=>JSON.stringify([demo?.workspace,id,workspace,model,canConsult]);
  const binding=bindingFor(chat);
  const automatic=useAutoSources(canConsult?account:"",workspace,model,chat);
  const bundleLink=useChatBundle(store,bundleChat);
  const plugins=usePlugins(canConsult?account:"",binding,input,setInput,fail,
    canPickSkill&&!blocked?()=>work.choose("weekly"):undefined,bundleLink.literal,showInstalled,mergeBlock);
  usePluginTickets(account,plugins.active?.run,work.editor?.review?.grant?.plugin);
  function bindDocument(id:string) {
    plugins.bindDocument(bindingFor(id));
    automatic.bindDocument(id);
    bundleLink.bind(id,false);
  }

  const [market,setMarket]=useState<{binding:string;entry?:Market["entry"];skillQuery?:string}>();
  const [sourceDialog,setSourceDialog]=useState<{binding:string;review?:string;source?:string;features?:string[]}>();
  const [sourcePicks,setSourcePicks]=useState<{binding:string;items:ConnectorPick[]}>();
  const selectedSources=sourcePicks?.binding===binding?sourcePicks.items:[];
  const skillSource=work.writing?.connection;
  const wrongSource=!!skillSource && selectedSources.some(item=>item.id!==skillSource.id);
  const selected=work.writing?.spec;
  const skill=selected && "key" in selected ? selected : undefined;
  useLayoutEffect(()=>{
    if(!skill)return;
    const changed=(e:Event)=>{if(e instanceof CustomEvent&&e.detail===skill.key)removedSkill();};
    window.addEventListener("galpi-skill-removed",changed);
    return ()=>window.removeEventListener("galpi-skill-removed",changed);
  },[skill,removedSkill]);
  useLayoutEffect(()=>{
    setMarket(current=>current?.binding===binding?current:undefined);
    setSourceDialog(current=>current?.binding===binding?current:undefined);
    setSourcePicks(current=>current?.binding===binding?current:undefined);
  },[binding]);

  // A read from an old view must not win after switching away and back.
  const scope=useMemo(()=>({binding}),[binding,blocked,canPickSkill,skill?.key,skill?.sha256,skillSource?.id]);
  const current=useAction(()=>canConsult&&!blocked?scope:undefined);
  const pending=useRef<AbortController|null>(null);
  useLayoutEffect(()=>()=>pending.current?.abort(),[scope]);
  const showSources=(review?:string)=>{
    if(current()===scope)setSourceDialog({binding,review});
  };
  const changeSources=(items:ConnectorPick[])=>{
    if(current()===scope)setSourcePicks(items.length?{binding,items}:undefined);
  };
  const clearSources=()=>setSourcePicks(undefined);
  function openMarket(entry?:Market["entry"]) {
    pending.current?.abort();
    setMarket({binding,entry});
  }
  function openSkillMarket(query:string) {
    if(!canPickSkill||current()!==scope)return;
    pending.current?.abort();
    setMarket({binding,skillQuery:query});
  }
  // Escape closes only the top dialog. Leave the picker and its search in
  // place until the user actually starts another action in the market.
  function leaveMarket() {
    setMarket(undefined);
    if(market?.skillQuery!==undefined)work.choose(false);
  }
  const readInput=useAction(()=>input);
  const performTool:Market["onAction"]=async(action,kind,item,example)=>{
    if(kind==="bundle" || kind==="agent" || current()!==scope)return;
    leaveMarket();
    pending.current?.abort();
    if(kind==="plugin"){
      if(item?.builtin){
        if(action==="run")void plugins.launchNative(item);
        return;
      }
      if(action!=="query"&&action!=="apply")void plugins.market(action,item?.id,item?.version,item?.permissions);
      return;
    }
    if(kind==="connector"){
      if(action==="manage"){window.open("/work/ops/connectors","_blank","noopener");return;}
      if(skillSource&&skillSource.id!==item?.id){fail("선택한 스킬의 연결 자료원이 다릅니다. 먼저 스킬을 해제하세요.");return;}
      setSourceDialog({binding,source:item?.id,features:item?.features?.map(feature=>feature.id)});
      return;
    }
    if(!canPickSkill)return;
    if(action==="register")return work.choose("newSkill");
    if(!item||action==="manage")return work.choose(item&&!item.builtin?{skill:item.id}:"skill");
    const request=new AbortController();
    pending.current=request;
    try{
      const result=await marketSkill(work.auth,item.id,item.version,action==="add",request.signal);
      if(request.signal.aborted||current()!==scope)return;
      if(action==="add")work.choose({skill:item.id});
      else if(work.compose(result)&&example){
        const draft=readInput();
        setInput(draft?draft+"\n"+example:example);
      }
    }catch(error){
      if(!request.signal.aborted&&current()===scope)fail(explain(error));
    }finally{
      if(pending.current===request)pending.current=null;
    }
  };

  const marketOpen=canConsult&&market?.binding===binding;
  // The skill chooser and bundle detail still belong to their calling dialogs.
  const marketPage=marketOpen&&!!account&&!market.entry&&market.skillQuery===undefined&&!mobile;
  const shortcuts=canConsult&&demo?.toolBundles&&bundleLink.id&&account&&<ChatBundle
    key={JSON.stringify([binding,bundleChat,bundleLink.id])}
    account={account} workspace={workspace} model={model} bundle={bundleLink.id}
    disabled={blocked||plugins.pending} paused={marketOpen||!!plugins.dialog}
    skills={canPickSkill} selected={skill?.key} close={bundleLink.detach}
    details={plugin=>openMarket({bundle:bundleLink.id,plugin})}
    use={tool=>performTool(tool.kind==="skill"?"apply":tool.kind==="plugin"?"run":"query",tool.kind,tool)}/>;
  const sources=<>
    {model!==OFFLINE_MODEL&&canConsult&&!blocked&&!skillSource&&!selectedSources.length&&!marketOpen&&!sourceDialog&&!plugins.dialog&&
      automatic.saveFailed&&<div className="auto-sources auto-row" role="alert">
        {automatic.error}<button type="button" className="secondary" onClick={()=>showSources()}>설정 확인</button>
      </div>}
    {skillSource && canConsult && (!selectedSources.length || wrongSource) &&
      <div className="skill-source-callout" role="group" aria-label="스킬 연결 자료원">
        <span><b>{skillSource.required?"필수":"선택"} 자료원</b> · {skillSource.purpose}
          {wrongSource && <small role="alert">첨부한 자료와 다릅니다. 교체하거나 첨부를 해제하세요.</small>}</span>
        <button className="secondary" type="button" disabled={blocked} onClick={()=>showSources()}>
          <Icon name="search" size={15}/>자료원 조회
        </button>
      </div>}
    {!!selectedSources.length && <ConnectorPicks items={selectedSources} blocked={blocked} review={showSources}
      remove={token=>changeSources(selectedSources.filter(item=>item.token!==token))}/>}
  </>;
  const dialogs=<>
    {marketOpen&&account&&<ToolMarket mergeBlock={mergeBlock} docked={marketPage} account={account} workspace={workspace} model={model} skills={canPickSkill}
      automatic={automatic} skillQuery={market.skillQuery}
      collections={openCollections&&!blocked?agent=>{
        if(current()!==scope)return;
        leaveMarket();openCollections(agent);
      }:undefined}
      entry={demo?.toolBundles||market.entry?.notifications?market.entry:undefined} close={()=>setMarket(undefined)} onAction={performTool} start={(question,bundle)=>{
        if(current()!==scope)return;
        leaveMarket();start(question,bundle);
      }}/>}
    {plugins.dialog}
    {canConsult&&sourceDialog?.binding===binding&&account&&<ConnectorSources account={account}
      uploadOriginal={blocked||demo?.enabled?undefined:file=>{
        if(current()===scope){setSourceDialog(undefined);upload(file);}
      }}
      automaticControls={!skillSource&&!sourceDialog.source?<AutoChatSettings auto={automatic}/>:undefined}
      features={skillSource?undefined:sourceDialog.features}
      model={model} workspace={workspace} onlyId={skillSource?.id??sourceDialog.source} close={()=>setSourceDialog(undefined)}
      openLibrary={()=>{if(current()===scope){setSourceDialog(undefined);openLibrary();}}}
      selection={selectedSources} change={changeSources} review={sourceDialog.review} question={input}/>}
  </>;
  return {plugins,bundleLink,bindDocument,openMarket,marketOpen,marketPage,leaveMarket,openSkillMarket,showSources,clearSources,selectedSources,skillSource,wrongSource,
    shortcuts,sources,dialogs,autoSources:automatic.draft,resetAutoSources:automatic.reset,
    restoreAutoSources:(space:string,groups?:SourceGroup[])=>automatic.restoreDraft(account,space,groups),
    automatic,autoSaving:automatic.saving,autoSaveFailed:automatic.saveFailed};
}
