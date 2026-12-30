import {useEffect,useLayoutEffect,useRef,useState,type RefObject} from "react";
import {createPortal} from "react-dom";
import {Icon,Modal,useAction} from "./ui";
import "./pluginService.css";

type Operation={method:"GET"|"POST";endpoint:string;label:string;query?:string[]};
type Service={name:string;url:string;login:boolean;loginUrl?:string;revision?:string;apis:Operation[]};
type Issue={code:string;file:string;line:number;reason:string;fix:string};
export type PluginTicket={issues?:Issue[];restoreScope?:"inputs"|"results"|"unknown";src:string;run:string;resume?:string;service?:Service;
  previousWork?:{version:number;resume:string}[]};
type RequestData=Record<string,unknown>|FormData;
type Challenge={login:Service};
type Pending={service:Service;data:RequestData;finish:(ticket?:PluginTicket)=>void};

class PluginError extends Error {
  constructor(readonly status:number,message:string){super(message);}
}
export async function pluginRequest<T>(account:string, data:RequestData,signal?:AbortSignal,finishOnClose=false):Promise<T> {
  const form=data instanceof FormData;
  const bodyData=form?data:JSON.stringify(data);
  const response=await fetch("/work/plugins",{
    method:"POST",credentials:"same-origin",cache:"no-store",redirect:"error",signal,
    keepalive:finishOnClose&&typeof bodyData==="string"&&new TextEncoder().encode(bodyData).length<=65536,
    headers:{"X-Galpi-Workspace":account,...(form?{}:{"Content-Type":"application/json"})},
    body:bodyData,
  });
  const body=await response.json().catch(()=>undefined);
  if(!response.ok||body===undefined)
    throw new PluginError(response.status,body?.error||"플러그인을 사용할 수 없습니다. 로그인과 공유 상태를 확인하세요.");
  return body;
}

export const blockedNotice="관리자가 이 버전의 실행을 긴급 차단했습니다. 계정에 저장한 작업은 내 저장 데이터에서 확인할 수 있습니다.";

// The server validates every request. Also close a static frame that makes
// no requests of its own after the edition or access grant changes.
export function usePluginWatch(account:string,run:string|undefined,expired:(run:string,blocked:boolean)=>void,epoch=0) {
  const close=useAction(expired);
  useEffect(()=>{
    if(!run)return;
    let cancelled=false,checking=false;
    async function check(){
      if(cancelled||checking||!run||document.hidden)return;
      checking=true;
      try {
        const valid=await pluginRequest<boolean|{blocked:true}>(account,{action:"check",run,explain:true});
        if(valid!==true&&!cancelled)close(run,!!valid&&valid.blocked);
      } catch { /* Retry transient failures. All capabilities are checked server-side. */ }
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
  },[account,run,epoch,close]);
}

function authenticated(data:RequestData,service:Service,credentials:Record<string,string>) {
  // Bind the answer to the configuration shown at consent, even if its URL stays the same.
  const {url:serviceUrl,revision:serviceRevision}=service;
  if(!(data instanceof FormData))return {...data,serviceUrl,serviceRevision,credentials};
  // Do not add credentials to the form that was used to request a preview.
  const copy=new FormData();
  data.forEach((value,key)=>copy.append(key,value));
  copy.set("serviceUrl",serviceUrl);
  if(serviceRevision!==undefined)copy.set("serviceRevision",serviceRevision);
  copy.set("credentials",JSON.stringify(credentials));
  return copy;
}

function Connect({account,prompt,close}:{account:string;prompt:Pending;close:(p:Pending,ticket?:PluginTicket)=>void}) {
  const {service}=prompt;
  const username=useRef<HTMLInputElement>(null);
  const password=useRef<HTMLInputElement>(null);
  const [working,setWorking]=useState(false);
  const [error,fail]=useState("");
  async function submit() {
    if(working)return;
    const credentials:Record<string,string>={};
    if(service.login){
      credentials.username=username.current!.value.trim();
      credentials.password=password.current!.value;
      password.current!.value="";
      if(!credentials.username||!credentials.password){fail("아이디와 비밀번호를 입력하세요.");return;}
    }
    setWorking(true);fail("");
    try {
      const result=await pluginRequest<PluginTicket|Challenge>(account,authenticated(prompt.data,service,credentials));
      if("login" in result)throw new PluginError(409,"서비스 설정을 다시 확인해야 합니다. 창을 닫고 다시 연결하세요.");
      close(prompt,result);
    } catch(e) {
      fail(e instanceof PluginError?e.message:"내부 서비스에 연결하지 못했습니다. 다시 시도해 주세요.");
      setWorking(false);
    }
  }
  // Preview is inside the library's disabled fieldset while the ticket is issued.
  return createPortal(<Modal variant="plugin-service" title={service.login?"내부 서비스 로그인":"내부 서비스 연결"}
    close={()=>close(prompt)}>
    <form autoComplete="off" className="panel-body" onSubmit={e=>{e.preventDefault();void submit();}}>
      <div className="ps-address">
        <strong><Icon name="shield" size={18}/>{service.name}</strong>
        <span>앱 주소 · {service.url}</span>
        {service.loginUrl&&<span>로그인 주소 · {service.loginUrl}</span>}
      </div>
      {service.login?<><p>이 서비스에 등록된 본인 계정으로 로그인하세요. 모두의 행정AI 서버는 이번 실행에만 인증을 사용합니다. 앱과 공유받은 동료에게 비밀번호를 전달하지 않습니다.</p>
        <label className="pl-field">서비스 아이디
          <input type="text" required ref={username} autoComplete="off" data-initial-focus disabled={working}/>
        </label>
        <label className="pl-field">서비스 비밀번호
          <input type="password" required ref={password} autoComplete="off" disabled={working}/>
        </label></>:<p>연결하면 이 앱이 아래의 내부 서비스를 이용할 수 있습니다.</p>}
      {!!service.apis.length&&<section className="ps-endpoints">
        <strong>앱이 사용할 수 있는 기능</strong>
        {service.apis.map(api=><div key={api.method+api.endpoint}>
          <b>{api.method==="GET"?"조회":"전송"} · {api.label}</b><small>{api.endpoint}</small>
        </div>)}
        <small>조회는 자동으로 실행될 수 있습니다. 전송은 매번 확인하며 미리보기에서는 차단됩니다.</small>
      </section>}
      {error&&<p role="alert">{error}</p>}
      <div className="plugin-actions">
        <button type="button" className="secondary" onClick={()=>close(prompt)}>취소</button>
        <button type="submit" className="primary" disabled={working}>{working?"연결 중…":service.login?"로그인하고 연결":"연결하기"}</button>
      </div>
    </form>
  </Modal>,document.body);
}

export function usePluginLaunch(account:string,scope="") {
  const [prompt,setPrompt]=useState<Pending>();
  const current=useRef<Pending|undefined>(undefined);
  const generation=useRef(0);
  useLayoutEffect(()=>{
    setPrompt(undefined);
    return ()=>{
      generation.current++;
      current.current?.finish();
      current.current=undefined;
    };
  },[account,scope]);
  function release(ticket?:PluginTicket) {
    if(ticket)void pluginRequest(account,{action:"release",run:ticket.run}).catch(()=>{});
  }
  function close(request:Pending,ticket?:PluginTicket){
    if(current.current!==request)return release(ticket);
    current.current=undefined;
    setPrompt(undefined);
    request.finish(ticket);
  }
  async function launch(data:RequestData):Promise<PluginTicket|undefined> {
    const before=generation.current;
    const response=await pluginRequest<PluginTicket|Challenge>(account,data);
    if(before!==generation.current){
      if("run" in response)release(response);
      return;
    }
    if(!("login" in response))return response;
    return new Promise(finish=>{
      current.current?.finish();
      current.current={service:response.login,data,finish};
      setPrompt(current.current);
    });
  }
  return {launch,dialog:prompt&&<Connect key={JSON.stringify([prompt.service.url,prompt.service.revision])}
    account={account} prompt={prompt} close={close}/>};
}

type ApiReply={status:number;body:string;contentType:string};
type Request={method:string;url:string;body:string|null};
type Write={port:MessagePort;request:Request;label:string};
function operation(service:Service,{method,url,body}:Request){
  if(typeof url!=="string"||url.length>8192||url.includes("#")||(method!=="POST"&&method!=="GET")||
     (method==="GET"?body!==null:typeof body!=="string"||body.length>65536))return;
  try {
    const address=new URL(url);
    if(address.username||address.password||address.origin!==new URL(service.url).origin)return;
    return service.apis.find(api=>{
      if(method!==api.method||api.endpoint!==url.split("?",1)[0])return false;
      let valid=true;
      address.searchParams.forEach((_,key)=>{if(!api.query?.includes(key))valid=false;});
      return valid;
    });
  }catch{return;}
}

function reply(port:MessagePort,message:{ok:true;value:ApiReply}|{ok:false;error:string}) {
  port.postMessage(message);
  port.close();
}

type GatewayProps={account:string;run:string;service:Service;frame:RefObject<HTMLIFrameElement|null>;
  preview?:boolean;blocked?:boolean};

export function ServiceGateway({account,run,service,frame,preview,blocked}:GatewayProps){
  const pending=useRef<Write|undefined>(undefined);
  const [confirm,show]=useState<Write>();
  const [notice,warn]=useState("");
  const requests=useRef(new Map<MessagePort,AbortController>());
  async function send(port:MessagePort,request:Request) {
    const abort=new AbortController();
    requests.current.set(port,abort);
    const expired="내부 서비스 연결이 만료됐습니다. 앱을 다시 열어 주세요.";
    try {
      const value=await pluginRequest<ApiReply>(account,{action:"service",run,...request,
        ...(request.method==="POST"?{approved:true}:{})},abort.signal);
      if(abort.signal.aborted)return;
      if(value.status===401)warn(expired);
      reply(port,{ok:true,value});
    }catch(e){
      if(abort.signal.aborted)return;
      const error=e instanceof PluginError?e.message:"내부 서비스 요청에 실패했습니다.";
      if(e instanceof PluginError&&[401,410].includes(e.status))warn(expired);
      reply(port,{ok:false,error});
    }finally{requests.current.delete(port);}
  }
  const receive=useAction((event:MessageEvent)=>{
    if(!frame.current||event.source!==frame.current.contentWindow||event.origin!=="null"||
      event.data?.type!=="galpi.service.v1"||event.ports.length!==1)return;
    const port=event.ports[0];
    const {method,url,body}=event.data;
    // Never forward user identity, arbitrary headers or a caller-supplied grant.
    const request={method,url,body};
    const api=operation(service,request);
    if(!api)return reply(port,{ok:false,error:"허용되지 않은 내부 서비스 요청입니다."});
    if(requests.current.size>=8)return reply(port,{ok:false,error:"진행 중인 요청이 많습니다. 잠시 후 다시 시도하세요."});
    if(method==="GET")return void send(port,request);
    if(preview)return reply(port,{ok:false,error:"미리보기에서는 내부 서비스에 전송할 수 없습니다."});
    if(blocked||pending.current||document.querySelector("dialog:modal"))
      return reply(port,{ok:false,error:"진행 중인 작업을 마친 뒤 다시 시도하세요."});
    // A cancelled fetch or a timed out XHR must not leave a stale write awaiting consent.
    port.onmessage=event=>{
      if(event.data?.type==="abort"&&pending.current?.port===port){
        pending.current=undefined;show(undefined);port.close();
      }
    };
    pending.current={port,request,label:api.label};
    show(pending.current);
  });
  useLayoutEffect(()=>{
    window.addEventListener("message",receive);
    return ()=>{
      window.removeEventListener("message",receive);
      pending.current?.port.close();
      pending.current=undefined;
      requests.current.forEach((abort,port)=>{abort.abort();port.close();});
      requests.current.clear();
    };
  },[receive,run]);
  function decide(entry:Write,allowed:boolean){
    if(pending.current!==entry)return;
    pending.current=undefined;show(undefined);
    entry.port.onmessage=null;
    if(allowed&&!blocked)void send(entry.port,entry.request);
    else reply(entry.port,{ok:false,error:"사용자가 전송을 거절했습니다."});
  }
  return <>
    {notice&&<small className="ps-alert" role="alert">{notice}</small>}
    {confirm&&<Modal variant="plugin-service plugin-service-approval" title="내부 서비스 전송 확인" close={()=>decide(confirm,false)}>
      <div className="panel-body">
        <div className="ps-address"><strong>{service.name} · {confirm.label}</strong>
          <span>POST {confirm.request.url}</span></div>
        <p>이 앱이 다음 내용을 내부 서비스로 보냅니다. 전송하면 실제 업무 데이터가 변경될 수 있습니다.</p>
        <pre>{confirm.request.body}</pre>
        <div className="plugin-actions">
          <button className="secondary" data-initial-focus onClick={()=>decide(confirm,false)}>거절</button>
          <button className="primary" disabled={blocked} onClick={()=>decide(confirm,true)}>전송 허용</button>
        </div>
      </div>
    </Modal>}
  </>;
}
