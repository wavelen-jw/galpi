import {useLayoutEffect, useRef, useState} from "react";
import {PluginSheet,validSheet} from "./PluginSheet";
import {privateData,privacyWarning} from "./pluginDraft";
import type {Chat,Doc} from "./chatTypes";
import {ConnectorSources,type ConnectorPick} from "./ConnectorSources";
import type {HostAccess} from "./onedit";
import {getStudioData,readIsolatedReply} from "./studioRun";
import {OFFLINE_MODEL, OFFLINE_NOTICE, postTurn} from "./turnStream";
import {Modal,useAction} from "./ui";
import {PluginWork} from "./PluginWork";
import {PluginFrame} from "./PluginFrame";
import {pluginRequest,type PluginTicket} from "./PluginService";
import {pluginPermissions} from "./pluginPermissions";
import type {PluginItem} from "./PluginLibrary";

export type PluginContext={
  account:string;auth:HostAccess;model:string;modelName:string;workspace:string;
  chat:Chat|null;files:Doc[];blocked:boolean;
  compose:(text:string)=>void;
  propose:(action:"create"|"edit",title:string,markdown:string,run:string)=>Promise<void>;
};
type Props=PluginTicket & {item:PluginItem;context:PluginContext;collapse:()=>void;expired:()=>void};
type Call={port:MessagePort;method:string;args:Record<string,unknown>;cancel:AbortController};
type Choice={id:string;label:string;value:string;role?:"user"|"assistant"};
const storage=["storage.get","storage.set","storage.delete"];
const promptLimit=32000, maxText=60000, selectionLimit=100000;

function argument(value:unknown,max=maxText) {
  if(typeof value!=="string" || !value.trim() || value.length>max)throw Error("요청 내용과 길이를 확인하세요.");
  return value;
}
function describe(chat:Chat|null):Choice[] {
  return chat?.turns.flatMap(t=>t.status==="completed"?[
    {id:t.id+":q",label:"내 질문",role:"user" as const,value:t.question},
    {id:t.id+":a",label:"답변",role:"assistant" as const,value:t.answer}
  ]:[]).filter(x=>x.value.trim())??[];
}
async function attachments(auth:HostAccess, candidates:Doc[], ids:string[]) {
  const available=await getStudioData<Doc[]>(auth,"/files");
  let remaining=selectionLimit;
  const files=[];
  for (const id of ids) {
    const prior=candidates.find(d=>d.id===id);
    const current=available.find(d=>d.id===id);
    if(!prior || !current || current.archived || !(current.approved||current.pending) ||
      current.version!==prior.version || current.workspace!==prior.workspace)
      throw Error("첨부파일의 버전이나 사용 권한을 확인하세요.");
    const pieces:string[]=[];
    let start=1;
    for(;;){
      const rows=await getStudioData<{body:string;n:number}[]>(auth,"/files/"+encodeURIComponent(id)+"/passages?start="+start);
      for(const row of rows){
        remaining-=row.body.length+1;
        if(remaining<0)throw Error("선택한 파일 내용이 10만 자를 넘습니다. 더 작은 파일을 선택하세요.");
        pieces.push(row.body);
      }
      if(rows.length<100)break;
      start=rows[rows.length-1].n+1;
    }
    if(!pieces.length)throw Error("첨부에서 읽을 수 있는 내용이 없습니다.");
    files.push({name:current.name,version:current.version,text:pieces.join("\n")});
  }
  return {files};
}
function reply(port:MessagePort, ok:boolean, result:unknown) {
  port.postMessage(ok?{ok,value:result}:{ok,error:result});
  port.close();
}
const consent:Record<string,string>={
  ai:"모델에 전송", "chat.read":"선택한 메시지 허용", "files.read":"선택한 파일 허용",
  "chat.write":"입력창에 넣기", "sources.read":"자료 선택하기", "document.propose":"온편집에서 검토",
};

export function PluginBridge({src,run,item,context,collapse,service,resume,previousWork,expired}:Props) {
  const frame=useRef<HTMLIFrameElement>(null);
  const current=useRef<Call|undefined>(undefined);
  const [ready,setReady]=useState(false);
  const [generation,reload]=useState(0);
  const [call,show]=useState<Call>();
  const [picking,pick]=useState(false);
  const [selected,select]=useState<string[]>([]);
  const [working,busy]=useState(false);
  const {auth,account,model,modelName,workspace,files,chat}=context;
  function authorize(method:string){
    return pluginRequest(account,{action:"authorize",run,method});
  }
  const finish=useAction((entry:Call,ok:boolean,value:unknown)=>{
    if(current.current!==entry)return;
    current.current=undefined;
    show(undefined);busy(false);pick(false);select([]);
    reply(entry.port,ok,value);
  });
  function reject(entry:Call) {
    entry.cancel.abort();
    finish(entry,false,"사용자가 요청을 취소했습니다.");
  }
  const receive=useAction(async(event:MessageEvent)=>{
    if(!frame.current || event.source!==frame.current.contentWindow || event.origin!=="null" ||
       event.data?.type!=="galpi.plugin.v1" || event.ports.length!==1)return;
    const port=event.ports[0];
    const {method,args}=event.data;
    const permission=storage.includes(method)?"storage":method;
    if(typeof method!=="string"||!item.permissions.includes(permission)||!args||typeof args!=="object"||Array.isArray(args)){
      reply(port,false,"허용되지 않은 기능 또는 요청입니다.");return;
    }
    if(method==="ai"&&model===OFFLINE_MODEL){reply(port,false,OFFLINE_NOTICE);return;}
    if(current.current||context.blocked||document.querySelector("dialog.plugin-service:modal")){reply(port,false,"진행 중인 작업을 마친 뒤 다시 시도하세요.");return;}
    const entry={port,method,args,cancel:new AbortController()};
    current.current=entry;
    try {
      if(permission==="storage"){
        const value=await pluginRequest(account,{action:"storage",run,method,args});
        finish(entry,true,value);return;
      }
      const fields=method==="sheet.read"?["columns"]:method==="sheet.write"?["rows","types"]:method==="document.propose"?["action","title","markdown"]:method==="ai"||method==="chat.write"?["text"]:[];
      if(Object.keys(args).some(k=>!fields.includes(k)))throw Error("지원하지 않는 입력 항목입니다.");
      if(method.startsWith("sheet.")&&!validSheet(method==="sheet.read",args))throw Error("열 이름과 표 형식을 확인하세요.");
      if(["ai","chat.write","document.propose"].includes(method)&&privateData(args))throw Error(privacyWarning);
      if(method==="ai"||method==="chat.write")argument(args.text,method==="ai"?promptLimit:maxText);
      if(method==="document.propose"){
        if(!["create","edit"].includes(args.action))throw Error("문서 작업을 확인하세요.");
        argument(args.title,120);
        argument(args.markdown);
      }
      await authorize(method);
      if(current.current===entry)show(entry);
    } catch(e){finish(entry,false,e instanceof Error?e.message:"요청을 처리할 수 없습니다.");}
  });
  useLayoutEffect(()=>{
    window.addEventListener("message",receive);
    return ()=>{
      window.removeEventListener("message",receive);
      const entry=current.current;
      current.current=undefined;
      if(entry){entry.cancel.abort();entry.port.close();}
    };
  },[receive,run]);
  const method=call?.method??"";
  const choices:Choice[]=method==="chat.read"?describe(chat):method==="files.read"?
    files.filter(d=>!d.archived&&(d.approved||d.pending)).map(d=>({id:d.id,label:"v"+d.version,value:d.name})):[];
  const choosing=method==="chat.read"||method==="files.read";
  const text=method==="document.propose"?String(call?.args.markdown):
    method==="ai"||method==="chat.write"?String(call?.args.text):"";
  const edit=call?.args.action==="edit";
  const openingDocument=working&&method==="document.propose";
  async function approve(entry:Call, source?:ConnectorPick) {
    if(current.current!==entry || working || context.blocked)return;
    busy(true);
    const signal=entry.cancel.signal;
    const live=async()=>{
      await authorize(entry.method);
      if(current.current!==entry || signal.aborted)throw Error("요청이 종료되었습니다.");
    };
    try {
      await live();
      let value:unknown=true;
      if(method==="sources.read"){
        if(!source){busy(false);pick(true);return;}
        const check=await pluginRequestSources(account,model,workspace,source.token);
        if(!check.valid.includes(source.token))throw Error("선택한 자료를 다시 확인하세요.");
        value={source:source.name,title:source.title,version:source.version,body:source.body,url:source.url??""};
      } else if(method==="chat.read"){
        if(!chat)throw Error("대화를 먼저 선택하세요.");
        const fresh=describe(await getStudioData<Chat>(auth,"/chats/"+encodeURIComponent(chat.id)));
        const messages=choices.filter(c=>selected.includes(c.id)&&fresh.some(f=>f.id===c.id&&f.value===c.value))
          .map(c=>({role:c.role,text:c.value}));
        if(!messages.length || messages.length!==selected.length)throw Error("대화가 변경됐습니다. 다시 선택하세요.");
        if(messages.reduce((n,m)=>n+m.text.length,0)>selectionLimit)throw Error("선택한 대화가 10만 자를 넘습니다.");
        value={messages};
      } else if(method==="files.read"){
        value=await attachments(auth,files,selected);
      } else if(method==="ai"){
        const stream=await postTurn(auth.apiRoot+"/plugins/run",{...auth.headers,"X-Galpi-Plugin":run},
          {text,model,approve:true,files:[]},{preview:false,common:true});
        const result=await readIsolatedReply(auth,stream,signal);
        value={answer:result.turn.answer,model};
      } else if(method==="chat.write"){
        collapse();
        context.compose(text);
      } else if(method==="document.propose"){
        collapse();
        await context.propose(edit?"edit":"create",String(entry.args.title),text,run);
      } else throw Error("알 수 없는 기능입니다.");
      if(choosing||method==="sources.read"){
        if(privateData(value))throw Error(privacyWarning);
      }
      await live();
      finish(entry,true,value);
    } catch(e){finish(entry,false,e instanceof Error?e.message:"요청을 처리할 수 없습니다.");}
  }
  const chosen=useRef(false);
  return <>
    {resume&&<PluginWork account={account} resume={resume} group={item.workKey} generation={generation}
      previousWork={previousWork} version={item.version} hasAccountWork={!!item.workUpdated}
      restart={()=>{setReady(false);reload(n=>n+1);}}
      packaged={item.kind!=="url"} standalone={item.kind!=="url"&&!item.permissions.length} run={run} frame={frame} ready={ready}
      blocked={context.blocked||!!call} expired={expired}/>}
    <PluginFrame key={generation} frame={frame} src={src} title={item.name} run={run} account={account} service={service} onReady={()=>setReady(true)}
      blocked={context.blocked||!!call}/>
    {call && picking && <ConnectorSources recipient={item.name} account={account} model={model} workspace={workspace}
      pick={p=>{chosen.current=true;pick(false);void approve(call,p);}}
      close={()=>{if(!chosen.current)reject(call);chosen.current=false;}}/>}
    {call && !picking && <Modal title={"플러그인 권한 요청 · "+pluginPermissions[method]}
      variant="plugin-approval" close={()=>{if(!openingDocument)reject(call);}}>
      <div className="panel-body">
        <strong>{item.name} · v{item.version}</strong>
        {method.startsWith("sheet.")?<PluginSheet account={account} run={run} args={call.args} read={method==="sheet.read"}
          signal={call.cancel.signal} blocked={context.blocked} live={async()=>{
            await authorize(method);
            if(current.current!==call||call.cancel.signal.aborted)throw Error("실행 권한을 다시 확인하세요.");
          }} done={value=>finish(call,true,value)} cancel={()=>reject(call)}/>:<>
        <p>{method==="ai"?modelName+"에 아래 요청만 전송하고 답변을 앱에 전달합니다. 모델 사용량에 포함됩니다.":
          method==="chat.read"?"현재 대화에서 앱에 전달할 메시지만 고르세요.":
          method==="files.read"?"입력창에 첨부한 파일 중 앱에 보낼 자료를 선택하세요. 추출한 텍스트만 전달합니다.":
          method==="chat.write"?"작성 중인 메시지에 아래 결과를 덧붙입니다. 전송하기 전에 수정할 수 있습니다.":
          method==="sources.read"?"자료원 검색에서 직접 조회하고 고른 한 건의 내용과 출처를 이 앱에 전달합니다.":
          edit?"열려 있는 문서의 선택 영역에 대한 수정 제안입니다. 적용 전에 온편집에서 검토하세요.":
          "새 문서 초안을 온편집에서 검토합니다. 저장은 직접 결정하세요."}</p>
        {method==="document.propose"&&<b>{String(call.args.title)}</b>}
        {text && <pre>{text}</pre>}
        {choosing && (!choices.length?<p role="status">{method==="files.read"?"먼저 대화 입력창에 파일을 첨부하세요.":"현재 대화에 선택할 메시지가 없습니다."}</p>:
          <div className="plugin-options">{choices.map(c=><label key={c.id}>
            <input type="checkbox" disabled={working} checked={selected.includes(c.id)}
              onChange={e=>select(e.currentTarget.checked?[...selected,c.id]:selected.filter(id=>id!==c.id))}/>
            <span><b>{c.label}</b>{c.value}</span></label>)}</div>)}
        <div className="plugin-actions">
          {!openingDocument && <button className="secondary" onClick={()=>reject(call)}>{working?"중지":"거절"}</button>}
          <button className="primary" disabled={context.blocked||working||(choosing&&!selected.length)}
            onClick={()=>void approve(call)}>{working?"처리 중…":consent[method]}</button>
        </div></>}
      </div>
    </Modal>}
  </>;
}

async function pluginRequestSources(account:string,model:string,workspace:string,token:string):Promise<{valid:string[]}> {
  const response=await fetch("/work/connectors",{method:"POST",credentials:"same-origin",redirect:"error",
    headers:{"Content-Type":"application/json","X-Galpi-Workspace":account},
    body:JSON.stringify({action:"list",model,workspace,tokens:[token]})});
  if(!response.ok)throw Error("선택한 자료를 다시 확인하세요.");
  return response.json();
}
