import {editorFeatures,editorSandbox} from "./editorFrame";
import {trackLiveFrame} from "./liveFrame";
import {canPrepareEditor} from "./editorResources";

// This frame has no document or ticket. Its browser-enforced permissions must
// match the destination exactly. Never pool an admitted frame or move it back.
export function createLiveFrame(origin:string,sandbox:string){
  const el=document.createElement("iframe");
  el.title="온편집 공동편집";
  el.setAttribute("sandbox",sandbox);
  el.referrerPolicy="no-referrer";
  el.allow=editorFeatures;
  el.src=origin+"/ai/live/";
  return el;
}

type Prepared={el:HTMLIFrameElement;dispose:()=>void;claim:()=>void;stop:()=>void;hold:(idle:boolean)=>()=>void};
export let prepared:Prepared|undefined;
export function prepareLiveFrame(origin:string,member:boolean,idle=false){
  if(!document.body||!("moveBefore" in Element.prototype)||!origin||!URL.canParse?.(origin)||
    new URL(origin).origin!==origin||!origin.startsWith("https://")||
    origin===location.origin||document.hidden||
    !canPrepareEditor())return;
  if(idle && prepared)return;
  const sandbox=editorSandbox(member,true);
  if(prepared?.el.isConnected && prepared.el.src===origin+"/ai/live/" &&
    prepared.el.getAttribute("sandbox")===sandbox)return prepared.hold(idle);
  prepared?.dispose();
  const el=createLiveFrame(origin,sandbox);
  el.hidden=true;
  el.inert=true;
  const stop=trackLiveFrame(el,origin);
  let timer:number;
  function claim(){
    clearTimeout(timer);
    if(prepared?.el===el)prepared=undefined;
  }
  function dispose(){
    if(prepared?.el!==el)return;
    claim();stop();el.remove();
  }
  let holder=0;
  function hold(background:boolean){
    const current=++holder;
    clearTimeout(timer);
    timer=window.setTimeout(dispose,background?45000:60000);
    return ()=>{
      if(prepared?.el!==el||holder!==current)return;
      // Changing from GuestPage or the invitation dialog to App takes
      // another render. An idle owner must not discard a renewed lease.
      clearTimeout(timer);
      timer=window.setTimeout(dispose,background?0:5000);
    };
  }
  prepared={el,claim,dispose,stop,hold};
  document.body.append(el);
  return hold(idle);
}

export async function lookup(data:object){
  const r=await fetch("/work/guest",{method:"POST",credentials:"same-origin",redirect:"error",referrerPolicy:"no-referrer",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
  if(!r.ok)throw Error(r.status===410?"링크가 만료·해제되었거나 공동편집이 끝났습니다. 초대자에게 새 링크를 요청하세요.":r.status===403?"입장 암호 또는 참여 권한을 확인해 주세요.":
    r.status===409||r.status===401?"로그인 또는 문서 상태가 바뀌었습니다. 링크를 다시 열어 주세요.":
    r.status===429?"잠시 후 다시 시도해 주세요.":r.status===422?"이름은 한글, 영문, 숫자, 공백 등 10자 이내로 입력하세요.":"공동 문서를 열 수 없습니다. 작성자에게 확인해 주세요.");
  return r.json();
}

// This small module runs independently of the chat bundle. Only look up
// the exact link in this tab. Joining, granting membership and redeeming a
// proof always require the form submission, including on signed-in visits.
type Invitation={members?:boolean;role?:"view"|"edit";expires?:number;download?:boolean;account?:string;password:boolean;liveOrigin?:string;collection?:boolean;form?:boolean;uploadOnly?:boolean;replaced?:boolean};
export const validJoinCode=/^T[a-f0-9]{16}\.[a-f0-9]{64}$/;
function inspect(code:string):Promise<Invitation>{
  if(!validJoinCode.test(code))return Promise.reject(Error("초대 링크를 확인해 주세요."));
  const [doc,token]=code.split(".");
  return lookup({doc,token});
}

let initial:{code:string;pending:Promise<Invitation>}|undefined;
if(import.meta.env.BASE_URL==="/work/" && typeof location!=="undefined" && location.hash.startsWith("#join=")){
  const code=location.hash.slice(6);
  if(validJoinCode.test(code)){
    const pending=inspect(code);
    initial={code,pending};
    void pending.then(info=>{
      if(initial?.pending===pending && location.hash==="#join="+code && info.liveOrigin && info.password===false)
        prepareLiveFrame(info.liveOrigin,!!info.account);
    }).catch(()=>{}); // GuestPage reports lookup errors, including early failures.
    window.setTimeout(()=>{if(initial?.pending===pending)initial=undefined;},60000);
  }
}
export function inspectInvitation(code:string){
  const current=initial;
  initial=undefined;
  return current?.code===code?current.pending:inspect(code);
}
