import {useLayoutEffect,useRef,useState,type RefObject} from "react";
import {pluginRequest} from "./PluginService";
import {Modal,useAction} from "./ui";

type Fields=Record<string,string|boolean>;
type Draft={fields:Fields;updated:number};
type Props={account:string;resume:string;run:string;frame:RefObject<HTMLIFrameElement|null>;
  ready:boolean;blocked:boolean;expired:()=>void};

// The server binds the opaque resume key to the installation, version and service identity.
// Never serialize a launch ticket, HTML, credentials, chat context or a pending action.
const prefix="galpi:plugin-work:v1:";
const limit=65536, slots=16;
const storageError="이 탭에 임시저장할 수 없습니다. 브라우저 저장 공간을 확인하세요.";
const tooLarge="입력값이 64 KiB 또는 128개를 넘어 최근 변경을 임시저장하지 못했습니다.";
const fieldKey=/^(?:text|search|number|date|time|datetime-local|week|month|range|color|checkbox|radio|textarea|select-one|select-multiple):(?:id:[a-zA-Z0-9_!~*'().%-]+|name:[a-zA-Z0-9_!~*'().%-]+:\d+|position:\d+)$/;

function valid(fields:unknown):fields is Fields{
  if(!fields||typeof fields!=="object"||Array.isArray(fields))return false;
  const entries=Object.entries(fields);
  return !!entries.length && entries.length<=128 && entries.every(([key,value])=>
    key.length<=256&&fieldKey.test(key)&&(typeof value==="boolean"||(typeof value==="string"&&value.length<=60000)));
}
function read(key:string):Draft|null|undefined{
  try{
    const raw=sessionStorage.getItem(key);
    if(raw===null)return null;
    if(raw.length>limit)return;
    const {fields,updated}=JSON.parse(raw);
    if(valid(fields)&&Number.isFinite(updated))return {fields,updated};
  }catch{/* The app remains usable with browser storage disabled. */}
}
function write(key:string,draft:Draft):string{
  const raw=JSON.stringify(draft);
  if(!valid(draft.fields)||new TextEncoder().encode(raw).length>limit)return tooLarge;
  try{
    if(sessionStorage.getItem(key)===null){
      const keys=Object.keys(sessionStorage).filter(k=>k.startsWith(prefix));
      if(keys.length>=slots){
        const oldest=keys.map(k=>({k,t:read(k)?.updated??0})).sort((a,b)=>a.t-b.t);
        sessionStorage.setItem(key,raw);
        for(const {k} of oldest.slice(0,keys.length-slots+1))sessionStorage.removeItem(k);
        return "";
      }
    }
    sessionStorage.setItem(key,raw);
    return "";
  }catch{return storageError;}
}
// Ignore queued iframe messages between logout and the tab reload.
let sessionEpoch=0;
export function clearPluginWork(){
  sessionEpoch++;
  try{
    for(const key of Object.keys(sessionStorage))if(key.startsWith(prefix))sessionStorage.removeItem(key);
  }catch{/* Storage disabled. */}
}

export function PluginWork({account,resume,run,frame,ready,blocked,expired}:Props){
  const key=prefix+encodeURIComponent(account)+":"+resume;
  const [epoch]=useState(sessionEpoch);
  const [initial]=useState(()=>read(key));
  const latest=useRef(initial);
  const [pending,offer]=useState(!!initial);
  const [saved,mark]=useState(!!initial);
  const [notice,say]=useState("");
  const [error,fail]=useState(initial===undefined?storageError:"");
  const [restoring,wait]=useState(false);
  const [confirm,ask]=useState(false);
  const request=useRef<AbortController|null>(null);
  const timer=useRef(0);
  const available=useAction(()=>epoch===sessionEpoch&&ready&&!blocked&&!document.querySelector("dialog:modal"));
  function stop(){
    window.clearTimeout(timer.current);
    timer.current=0;
    request.current?.abort();
    request.current=null;
    wait(false);
  }
  const receive=useAction((event:MessageEvent)=>{
    if(epoch!==sessionEpoch||!frame.current||event.source!==frame.current.contentWindow||event.origin!=="null"||event.ports.length)return;
    const data=event.data;
    if(data?.type==="galpi.restored.v1"){
      const total=Object.keys(latest.current?.fields??{}).length;
      if(!timer.current||!Number.isInteger(data.count)||data.count<0||data.count>total)return;
      stop();
      if(!data.count)return fail("일치하는 입력란이 없습니다. 해당 화면을 열고 다시 시도하세요.");
      offer(false);
      say(data.count===total?"입력값 "+total+"개를 복원했습니다.":"입력값 "+total+"개 중 "+data.count+"개를 복원했습니다.");
      return;
    }
    if(data?.type!=="galpi.work.v1"||latest.current===undefined||confirm)return;
    if(pending||request.current){
      if(!request.current)fail("복원하거나 임시저장을 삭제한 뒤부터 새 입력값을 저장합니다.");
      return;
    }
    if(data.overflow===true)return fail(tooLarge);
    if(!valid(data.fields))return;
    const draft={fields:{...latest.current?.fields,...data.fields},updated:Date.now()};
    const issue=write(key,draft);
    if(issue)return fail(issue);
    latest.current=draft;
    mark(true);say("");fail("");
  });
  useLayoutEffect(()=>{
    window.addEventListener("message",receive);
    return ()=>{
      window.removeEventListener("message",receive);
      request.current?.abort();
      window.clearTimeout(timer.current);
    };
  },[receive]);
  async function restore(){
    const draft=latest.current;
    if(!pending||!draft||request.current||!available())return;
    const controller=new AbortController();
    request.current=controller;
    wait(true);fail("");
    try{
      const allowed=await pluginRequest<boolean>(account,{action:"check",run},controller.signal);
      if(controller.signal.aborted)return;
      if(allowed!==true){stop();expired();return;}
      const target=frame.current?.contentWindow;
      if(!target||!available()){stop();fail("진행 중인 요청을 마친 뒤 다시 시도하세요.");return;}
      // Opaque sandbox origins require "*". Only address this launch's iframe.
      timer.current=window.setTimeout(()=>{stop();fail("앱에서 복원을 확인하지 못했습니다. 입력란을 확인하세요.");},4000);
      target.postMessage({type:"galpi.restore.v1",fields:draft.fields},"*");
    }catch{
      if(!controller.signal.aborted){stop();fail("실행 권한을 확인하지 못했습니다. 연결을 확인하고 다시 시도하세요.");}
    }
  }
  function discard(){
    ask(false);
    try{sessionStorage.removeItem(key);}catch{fail("임시저장을 삭제하지 못했습니다.");return;}
    latest.current=null;
    offer(false);mark(false);fail("");say("임시저장을 삭제했습니다.");
  }
  return <div className={"plugin-work"+(pending?" plugin-work-pending":"")}>
    <span role={error?"alert":"status"}>{error||(pending&&initial?
      "이 탭에 임시저장한 입력값 "+Object.keys(initial.fields).length+"개 · "+new Date(initial.updated).toLocaleString("ko-KR",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"}):
      (notice?notice+" ":"")+(saved?"이 탭에 임시저장됨":"수정한 입력값은 이 탭에 임시저장됩니다."))}</span>
    {saved&&<button type="button" disabled={restoring} onClick={()=>ask(true)}>임시저장 삭제</button>}
    {pending&&<button type="button" className="primary" disabled={!ready||blocked||restoring}
      onClick={()=>void restore()}>{restoring?"복원 중…":"입력값 복원"}</button>}
    {confirm&&<Modal title="임시저장 삭제" close={()=>ask(false)}>
      <div className="panel-body pl-stack">
        <p>이 탭에 임시저장된 입력값을 삭제할까요? 화면에 입력한 내용과 개인 저장소의 데이터는 유지됩니다.</p>
        <div className="plugin-actions">
          <button className="secondary" data-initial-focus onClick={()=>ask(false)}>취소</button>
          <button className="primary" onClick={discard}>삭제 확인</button>
        </div>
      </div>
    </Modal>}
  </div>;
}
