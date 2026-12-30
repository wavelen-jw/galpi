import {useEffect,useLayoutEffect,useRef,useState,type RefObject} from "react";
import {AccountWorkDialog,SaveWorkDialog} from "./AccountWorkDialog";
import {useAccountWriter,workRequest,type AccountCopy,type WorkRecord} from "./pluginAccount";
import {pluginRequest,type PluginTicket} from "./PluginService";
import {PluginArchive,downloadWork} from "./PluginArchive";
import {Modal,useAction} from "./ui";
import {invalidWork,previousDrafts,readDraft,removeDrafts,storageError,tooLarge,validFields,validState,workPrefix,writeDraft,type Draft} from "./pluginDraft";

type Props={account:string;resume:string;group?:string;run:string;frame:RefObject<HTMLIFrameElement|null>;
  previousWork:PluginTicket["previousWork"];version:number;generation:number;restart:()=>void;
  hasAccountWork:boolean;packaged:boolean;standalone:boolean;ready:boolean;blocked:boolean;expired:()=>void};
type FrameAction="restore"|"selection"|"probe"|"transfer";
const incompatible="이 버전과 호환되지 않습니다. 이전 저장본은 유지됩니다. 내용을 확인하거나 새로 시작하세요.";

// Ignore queued messages between logout and the tab reload.
let sessionEpoch=0;
export function clearPluginWork(){
  sessionEpoch++;
  removeDrafts();
}

export function PluginWork({account,resume,group,run,frame,ready,blocked,expired,standalone,previousWork,version,generation,restart,hasAccountWork,packaged}:Props){
  const key=workPrefix(account)+resume;
  const [epoch]=useState(sessionEpoch);
  const [initial]=useState(()=>readDraft(key));
  const [copies,list]=useState(()=>previousDrafts(account,previousWork??[],resume));
  const [selected,select]=useState<number>();
  const prior=copies.find(item=>item.version===selected)??copies[0];
  const [archive,showArchive]=useState(false);
  const [dialog,open]=useState<"save"|"copy"|"read"|"manage">();
  const {writer,status:accountStatus}=useAccountWriter(account,run);
  const [remote,chooseRemote]=useState<AccountCopy>();
  const [changed,requireRestart]=useState(false);
  const latest=useRef(initial);
  const [pending,offer]=useState(!!initial||(initial===null&&!!prior));
  const [saved,mark]=useState(initial);
  const migration=pending&&!saved?(remote?{version:remote.item.version,draft:remote.draft}:prior):undefined;
  const [workingTitle,title]=useState(initial?.link?.title??"");
  const [support,supported]=useState(false);
  const [notice,say]=useState("");
  const [error,fail]=useState(initial===undefined?storageError:"");
  const [busy,wait]=useState(false);
  const [confirm,ask]=useState(false);
  const [result,view]=useState<{text:string;review:boolean}>();
  const request=useRef<AbortController|null>(null);
  const channel=useRef<MessagePort|null>(null);
  const [connected,connect]=useState<number>();
  const sent=useRef<{id:string;action:FrameAction}|undefined>(undefined);
  const timer=useRef(0);
  const failedState=useRef(false);
  const available=useAction(()=>epoch===sessionEpoch&&ready&&!blocked&&!document.querySelector("dialog:modal"));
  function stop(){
    window.clearTimeout(timer.current);
    sent.current=undefined;
    request.current?.abort();
    request.current=null;
    wait(false);
  }
  // A link is a receipt for this exact tab copy. Editing invalidates it until
  // the server acknowledges the matching named work and revision.
  const attach=useAction((item?:WorkRecord)=>{
    const draft=latest.current;
    if(!draft||epoch!==sessionEpoch)return;
    const link=item?{title:item.title,key:item.key,revision:item.revision}:undefined;
    const copy={...draft,link};
    const issue=writeDraft(key,{...copy,group});
    if(issue){fail(issue);return;}
    latest.current=copy;mark(copy);title(item?.title??"");
  });
  useLayoutEffect(()=>{
    if(accountStatus.active&&!accountStatus.saving&&accountStatus.item)attach(accountStatus.item);
  },[accountStatus,attach]);
  function save(draft:Draft){
    draft={...draft,link:undefined};
    const issue=writeDraft(key,{...draft,group});
    if(issue){failedState.current=true;fail(issue);return false;}
    latest.current=draft;
    writer.update(draft);
    mark(draft);say("");fail("");
    return true;
  }
  const receive=useAction((event:MessageEvent)=>{
    if(epoch!==sessionEpoch||!frame.current||!channel.current||event.target!==channel.current||event.ports.length)return;
    const data=event.data;
    if(data?.type==="galpi.work.closed"){
      channel.current.close();
      channel.current=null;
      connect(undefined);
      stop();
      return;
    }
    if(data?.type==="galpi.work.ready"){supported(true);return;}
    if(data?.type==="galpi.work.compatible"&&sent.current?.action==="probe"&&sent.current.id===data.request){
      stop();
      if(data.compatible!==true)return fail(incompatible);
      // A second authorization binds the actual handoff to a still-live run.
      void send("transfer");
      return;
    }
    if(data?.type==="galpi.work.text"&&standalone&&sent.current?.action==="selection"&&sent.current.id===data.request){
      stop();
      if(typeof data.text!=="string"||!data.text.trim())return fail("앱에서 보관할 결과 부분을 드래그해 선택하세요.");
      if(data.text.length>65536)return fail(tooLarge);
      view({text:data.text,review:true});return;
    }
    if(data?.type==="galpi.restored.v1"){
      if(sent.current?.action==="transfer"&&sent.current.id===data.request&&migration){
        stop();
        const {draft}=migration;
        if(data.restored!==true||data.count!==Object.keys(draft.fields).length)return fail(incompatible);
        // Only a full acknowledgement produces a new copy. Never replace
        // an existing current-version draft or write to the previous key.
        if(readDraft(key)!==null)return fail("현재 저장본이 변경됐습니다. 앱을 다시 여세요.");
        // Remain pending on quota failure. An isolated next keystroke must
        // never be mistaken for a complete copy of the recovered result.
        if(!save({...draft,updated:Date.now()}))return;
        offer(false);requireRestart(false);
        if(remote?.item.connected&&remote.item.version===version){
          writer.enable(remote.item);
          say("계정 작업을 복원했습니다.");
        }else{
          title(remote?.item.title??"");
          say("이전 작업 사본 · 새 이름으로 저장하세요.");
        }
        chooseRemote(undefined);
        if(draft.excerpt)view({text:draft.excerpt,review:false});
        return;
      }
      const draft=latest.current;
      if(!draft||sent.current?.action!=="restore"||sent.current.id!==data.request)return;
      const total=Object.keys(draft.fields).length;
      stop();
      if(!Number.isInteger(data.count)||data.count<0||data.count>total||
         (draft.state&&data.restored!==true))return fail("앱이 저장한 작업을 복원하지 못했습니다. 이전 저장본은 유지됩니다.");
      if(!draft.state&&!data.count&&!draft.excerpt)return fail("일치하는 입력란이 없습니다. 해당 화면을 열고 다시 시도하세요.");
      offer(false);
      if(draft.excerpt)view({text:draft.excerpt,review:false});
      if(draft.state)say(data.count===total?"작업 결과를 복원했습니다.":"작업 결과를 복원했습니다. 일부 입력란은 일치하지 않습니다.");
      else if(total)say(data.count===total?"입력값 "+total+"개를 복원했습니다.":"입력값 "+total+"개 중 "+data.count+"개를 복원했습니다.");
      return;
    }
    if(data?.type==="galpi.work.sync"){
      const previous=latest.current;
      if(!previous||previous.state||pending||request.current||dialog||!validFields(data.fields))return;
      if(Object.keys(data.fields).length||previous.excerpt){
        save({...previous,fields:data.fields,updated:Date.now()});
      }else{
        try{sessionStorage.removeItem(key);}catch{fail(storageError);return;}
        latest.current=null;
        writer.stop();mark(null);say(accountStatus.active?"입력란이 초기화됐습니다. 계정에는 이전 저장본이 남아 있습니다.":"");fail("");
      }
      return;
    }
    const snapshot=data?.type==="galpi.state.v1";
    if((!snapshot&&data?.type!=="galpi.work.v1")||latest.current===undefined||confirm||result||archive||dialog)return;
    if(pending||request.current){
      if(!request.current)fail(migration?"이전 작업을 복원하거나 새로 시작한 뒤부터 변경을 저장합니다.":
        "복원하거나 임시저장을 삭제한 뒤부터 새 변경을 저장합니다.");
      return;
    }
    if(data.overflow===true){failedState.current=true;return fail(tooLarge);}
    if(snapshot){
      supported(true);
      if(!validState(data.state)||!validFields(data.fields)){
        failedState.current=true;
        return fail(invalidWork);
      }
      failedState.current=!save({state:data.state,fields:data.fields,updated:Date.now()});
      return;
    }
    // Do not mask an unsuccessful result save with a later keystroke.
    if(failedState.current||!validFields(data.fields)||!Object.keys(data.fields).length)return;
    save({...latest.current,fields:{...latest.current?.fields,...data.fields},updated:Date.now()});
  });
  useLayoutEffect(()=>{
    // One port per host-created iframe. A WindowProxy survives navigation,
    // whereas the original document's port cannot follow it to another page.
    let accepted=false;
    function accept(event:MessageEvent){
      if(epoch!==sessionEpoch||!frame.current||event.source!==frame.current.contentWindow||
         event.origin!=="null"||event.data?.type!=="galpi.work.connect"||event.ports.length!==1)return;
      const port=event.ports[0];
      if(accepted){port.close();return;}
      accepted=true;
      channel.current=port;
      port.onmessage=receive;
      connect(generation);
    }
    window.addEventListener("message",accept);
    return ()=>{
      window.removeEventListener("message",accept);
      channel.current?.close();
      channel.current=null;
      sent.current=undefined;
      request.current?.abort();
      request.current=null;
      window.clearTimeout(timer.current);
    };
  },[epoch,frame,generation,receive,run]);

  // A structured restore replaces the whole work area. Prevent accidental
  // edits before the person chooses which work to keep. Native-only forms
  // stay navigable so users can first open the matching page.
  useLayoutEffect(()=>{
    const app=frame.current;
    if(!app||!pending||(!initial?.state&&!migration?.draft.state&&!changed))return;
    app.inert=true;
    return ()=>{app.inert=false;};
  },[frame,pending,initial,migration,changed,ready]);

  // Start the compatibility check after the review dialog has closed.
  const probe=useAction(()=>void send("probe"));
  useEffect(()=>{if(remote&&ready&&connected===generation)probe();},[remote,probe,ready,connected,generation]);

  async function send(action:FrameAction|"view"|"history"|"download"|"current"){
    const moving=action==="probe"||action==="transfer";
    const draft=moving?migration?.draft:latest.current;
    if(request.current||epoch!==sessionEpoch||!ready||blocked||
      (action==="download"?!archive:!available())||((action==="restore"||moving)&&(!pending||!draft)))return;
    const target=channel.current;
    const controller=new AbortController();
    request.current=controller;
    wait(true);
    if(moving||action==="restore"||action==="selection")fail("");
    try{
      // A saved copy might have been deleted or changed in another tab
      // while its review dialog was open. Check it again at the handoff.
      const allowed=action==="transfer"&&remote?
        !!await workRequest<AccountCopy>(account,{method:"read",run,key:remote.item.key,revision:remote.item.revision,
          ...(!remote.item.connected?{confirm:true}:{})},controller.signal):
        await pluginRequest<boolean>(account,{action:"check",run},controller.signal);
      if(controller.signal.aborted)return;
      if(allowed!==true||epoch!==sessionEpoch){stop();expired();return;}
      if(action==="download"){
        stop();
        if(prior)downloadWork(prior);
        return;
      }
      if(!available()){stop();fail("진행 중인 요청을 마친 뒤 다시 시도하세요.");return;}
      if(action==="current"){
        stop();
        if(draft)downloadWork({version,draft});
        return;
      }
      if(action==="history"){stop();showArchive(true);return;}
      if(action==="view"){
        stop();
        if(draft?.excerpt)view({text:draft.excerpt,review:false});
        return;
      }
      if(!target||target!==channel.current){stop();fail("앱을 다시 열어 작업 연결을 확인하세요.");return;}
      const id=crypto.getRandomValues(new Uint32Array(4)).join("-");
      // Position-only inputs are safe to match only on the same installation
      // of the same packaged edition. URL pages may change between visits.
      const samePackage=moving&&packaged&&remote?.item.connected&&remote.item.version===version;
      sent.current={action,id};
      timer.current=window.setTimeout(()=>{stop();fail("앱에서 응답을 받지 못했습니다. 이전 저장본은 유지됩니다.");},4000);
      if(action==="probe"&&draft){
        target.postMessage({type:"galpi.work.probe",request:id,samePackage,keys:Object.keys(draft.fields),version:draft.state?.v});
        return;
      }
      if(action==="transfer")requireRestart(true);
      // Return only the input and work payload to this exact sandbox. Never
      // return a text selection, launch ticket, pending action or user identity.
      target.postMessage(action==="selection"?{type:"galpi.work.selection",request:id}:
        {type:"galpi.restore.v1",request:id,upgrade:moving,samePackage,fields:draft?.fields,...(draft?.state?{state:draft.state}:{})});
    }catch(e){
      if(!controller.signal.aborted){stop();fail(e instanceof Error?e.message:"실행 권한을 확인하지 못했습니다. 연결을 확인하고 다시 시도하세요.");}
    }
  }
  function startFresh(){
    chooseRemote(undefined);
    offer(false);fail("");say("새 작업을 시작합니다.");
    if(changed){requireRestart(false);restart();}
  }
  function removePrevious(){
    if(!prior||epoch!==sessionEpoch)return;
    try{sessionStorage.removeItem(prior.key);}catch{fail(storageError);showArchive(false);return;}
    list(copies.filter(item=>item.key!==prior.key));select(undefined);showArchive(false);fail("");
    if(migration&&!remote&&copies.length===1)startFresh();
  }
  function resetWork(){
    try{sessionStorage.removeItem(key);}catch{fail(storageError);return false;}
    latest.current=null;mark(null);offer(false);writer.stop();chooseRemote(undefined);
    failedState.current=false;title("");say("");fail("");supported(false);requireRestart(false);
    restart();
    return true;
  }
  function discard(){
    ask(false);
    try{sessionStorage.removeItem(key);}catch{fail("임시저장을 삭제하지 못했습니다.");return;}
    channel.current?.postMessage({type:"galpi.work.forget"});
    latest.current=null;
    writer.stop();title("");
    failedState.current=false;
    offer(false);mark(null);fail("");say("임시저장을 삭제했습니다.");
  }

  const state=saved?.state;
  const disabled=!ready||blocked||busy||!!accountStatus.saving;
  const disconnected=connected!==generation;
  const locked=!!(saved&&!saved.link)||failedState.current||initial===undefined||!!accountStatus.error;
  const canSave=!!saved&&!pending&&!failedState.current;
  const name=workingTitle||"이름 없는 작업";
  const status=error||accountStatus.error||(ready&&disconnected?"작업 연결 대기 중 · 연결되지 않으면 앱을 다시 여세요.":migration?
    "v"+migration.version+" 작업 복원 가능":pending&&saved?"이 탭에 임시저장된 작업":
    accountStatus.saving?"저장 중…":accountStatus.active?"자동 저장됨":
    saved?.link?"저장됨 · 자동 저장 꺼짐":notice||(
      saved?"이 탭에만 저장됨":hasAccountWork?"저장한 작업 있음":"시작 전"));
  const capability=support||state?"결과·목록과 입력 복원":"일반 입력만 복원";
  function selectWork(copy:AccountCopy){
    if(epoch!==sessionEpoch||disabled||locked)return;
    open(undefined);
    // A fresh frame prevents controls, callbacks or delayed messages from
    // the previous work from leaking into the selected one.
    if((saved||changed)&&!resetWork())return;
    offer(true);fail("");chooseRemote(copy);
  }
  function manage(before:WorkRecord,after?:WorkRecord){
    if(latest.current?.link?.key!==before.key&&accountStatus.item?.key!==before.key)return;
    // A rename from an outdated screen must never rebase local edits onto
    // someone else's revision.
    if(after&&accountStatus.item?.revision===before.revision)writer.enable(after);
    else if(after&&latest.current?.link?.revision===before.revision)attach(after);
    else {writer.stop();attach();say("이 탭에만 저장됨");}
  }
  return <div className={"plugin-work"+(pending?" plugin-work-pending":"")}>
    <span role={error||accountStatus.error?"alert":"status"}>
      <b title={name}>{name}</b><small>{status} · {capability}</small>
    </span>
    {pending&&saved?<button type="button" className="primary" disabled={disabled||disconnected} onClick={()=>void send("restore")}>이 탭 복원</button>:
      migration?<><button type="button" disabled={disabled} onClick={startFresh}>새로 시작</button>
        <button type="button" className="primary" disabled={disabled||disconnected} onClick={()=>void send("probe")}>이전 작업 복원</button></>:
      <button type="button" className="primary" disabled={disabled||!canSave||accountStatus.active} onClick={()=>open("save")}>저장</button>}
    <button type="button" disabled={disabled||disconnected} onClick={()=>open("read")}>이어서 작업</button>
    <button className="icon-btn" type="button" disabled={disabled} aria-label="작업 관리" title="작업 관리" onClick={()=>open("manage")}>•••</button>
    {dialog==="manage"&&<Modal title="작업 관리" variant="plugin-archive" close={()=>open(undefined)}>
      <div className="panel-body pl-stack">
        <strong>{name} · {capability}</strong>
        <small>{support||state?"앱이 보관한 작업 결과와 직접 작성한 입력을 복원합니다.":
          "일반 입력만 복원합니다. 결과와 목록은 제작자가 등록 화면의 개발 지시문에서 작업 복원 규격을 적용해야 합니다."}</small>
        {canSave&&<button className="secondary" onClick={()=>open("copy")}>다른 이름으로 저장</button>}
        {accountStatus.active&&<button className="secondary" onClick={()=>{writer.stop();open(undefined);}}>자동 저장 끄기</button>}
        {locked&&<small>다른 작업을 시작하기 전에 현재 작업을 저장하세요.</small>}
        <button className="secondary" disabled={locked} onClick={()=>{open(undefined);resetWork();}}>새 작업</button>
        {standalone&&!pending&&!support&&<>
          {saved?.excerpt&&<button className="secondary" onClick={()=>{open(undefined);view({text:saved.excerpt!,review:false});}}>보관한 문안</button>}
          <button className="secondary" disabled={disconnected} onClick={()=>{open(undefined);requestAnimationFrame(()=>void send("selection"));}}>선택 문안 보관</button>
        </>}
        {prior&&<button className="secondary" onClick={()=>{open(undefined);requestAnimationFrame(()=>void send("history"));}}>이전 작업 보기</button>}
        {saved&&<>
          <button className="secondary" onClick={()=>{open(undefined);requestAnimationFrame(()=>void send("current"));}}>현재 저장본 내려받기</button>
          <button className="secondary" onClick={()=>{open(undefined);ask(true);}}>임시저장 삭제</button>
        </>}
      </div>
    </Modal>}
    {(dialog==="save"||dialog==="copy")&&saved&&<SaveWorkDialog account={account} run={run} draft={saved}
      suggestion={dialog==="copy"?name+" 사본":workingTitle||undefined}
      close={()=>open(undefined)} done={item=>{
        if(epoch!==sessionEpoch)return;
        open(undefined);fail("");say("");writer.enable(item);
      }}/>}
    {dialog==="read"&&<AccountWorkDialog account={account} run={run} version={version} close={()=>open(undefined)}
      manage={manage} locked={locked} restore={selectWork}/>}
    {archive&&prior&&<PluginArchive items={copies} selected={prior} canRestore={!!migration&&!remote} busy={busy}
      choose={it=>{select(it.version);if(migration)fail("");}} close={()=>showArchive(false)} download={()=>void send("download")} remove={removePrevious}/>}
    {result&&<Modal title={result.review?"선택 문안 보관":"보관한 결과 문안"} close={()=>view(undefined)}>
      <div className="panel-body pl-stack">
        <p>{result.review?"민감한 내용이 없는지 확인하세요. 이 탭에 보관한 이전 문안은 교체됩니다.":"선택한 텍스트입니다. 앱의 목록이나 계산 상태는 복원되지 않습니다."}</p>
        <label className="pl-field">결과 문안<textarea rows={7} readOnly value={result.text}/></label>
        <div className="plugin-actions">
          <button className="secondary" data-initial-focus onClick={()=>view(undefined)}>닫기</button>
          {result.review&&<button className="primary" onClick={()=>{
            save({fields:{},...latest.current,updated:Date.now(),excerpt:result.text});view(undefined);
          }}>이 탭에 보관</button>}
        </div>
      </div>
    </Modal>}
    {confirm&&<Modal title="임시저장 삭제" close={()=>ask(false)}>
      <div className="panel-body pl-stack">
        <p>이 탭의 v{version} 작업 결과·입력값·문안을 삭제할까요? 다른 버전과 개인 저장소 데이터는 유지됩니다.</p>
        <div className="plugin-actions">
          <button className="secondary" data-initial-focus onClick={()=>ask(false)}>취소</button>
          <button className="primary" onClick={discard}>삭제 확인</button>
        </div>
      </div>
    </Modal>}
  </div>;
}
