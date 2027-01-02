import {useEffect,useRef,useState} from "react";
import {OneditHostClient,openApprovalDigest} from "onedit-ai-host-sdk";
import {hash,requireSame} from "./editorBinding";
import {Modal} from "./ui";

type Plan={editorOrigin:string;ticket:string;sessionId:string;sessionProof:string;
  permissions:Parameters<typeof OneditHostClient.connect>[2]["permissions"];
  file:Parameters<typeof openApprovalDigest>[3];expiresAt:number;operationId:string};
type Grant=Pick<Plan,"sessionId"|"sessionProof">;

// Read the same immutable bytes as download, without a personal chat, draft or live room.
export function SharedReader({call,team,doc,source,grant,name,close}:{
  call:(path:string,data?:object)=>Promise<unknown>;team:string;doc:string;source:string;
  grant:string;name:string;close:()=>void;
}){
  const frame=useRef<HTMLIFrameElement>(null);
  const [ready,show]=useState(false);
  const [error,fail]=useState("");
  const [attempt,retry]=useState(0);
  useEffect(()=>{
    const el=frame.current!;
    let proof:Grant|undefined,client:OneditHostClient|undefined,stopped=false,checking=false;
    const abort=new AbortController();
    const timer=setTimeout(()=>reject("문서를 여는 시간이 길어지고 있습니다."),45000);
    const release=()=>{if(proof)void call("/reader/close",proof).catch(()=>{});proof=undefined;};
    function stop(){
      stopped=true;
      clearTimeout(timer);
      abort.abort();
      client?.close();
      release();
    }
    function reject(text:string){
      if(stopped)return;
      stop();show(false);fail(text);
    }
    async function check(){
      if(!proof||checking||stopped)return;
      checking=true;
      try{await call("/reader/check",proof);}
      catch{reject("공유 권한이나 연결 상태를 확인할 수 없어 열람을 종료했습니다.");}
      finally{checking=false;}
    }
    async function load(){
      const blob=await call("/"+team+"/docs/"+doc+"/"+source+"/download") as Blob;
      const bytes=await blob.arrayBuffer(),sha256=await hash(bytes);
      if(stopped)return;
      const plan=await call("/reader/start",{team,doc,source,grant,size:bytes.byteLength,sha256}) as Plan;
      proof={sessionId:plan.sessionId,sessionProof:plan.sessionProof};
      if(stopped)return release();
      const {editorOrigin:origin}=plan;
      await new Promise<void>((resolve,reject)=>{
        function receive(e:MessageEvent){
          if(e.origin!==origin||e.source!==el.contentWindow)return;
          if(e.data?.type==="galpi-pending"&&plan.ticket){
            el.contentWindow!.postMessage({type:"galpi-admit",ticket:plan.ticket},origin);
            plan.ticket="";
          }else if(e.data?.type==="galpi-ready"){
            window.removeEventListener("message",receive);
            resolve();
          }else if(e.data?.type==="galpi-denied")reject(Error("denied"));
        }
        window.addEventListener("message",receive,{signal:abort.signal});
        el.src=origin+"/galpi-connect";
      });
      const connection=await OneditHostClient.connect(el,origin,{...proof,permissions:plan.permissions,checkedOpen:true});
      client=connection.client;
      if(stopped)return client.close();
      const {binding}=await client.request("getState",{});
      const digest=await openApprovalDigest(plan.sessionId,plan.operationId,binding,plan.file,plan.expiresAt);
      if(stopped)return;
      const approval=await call("/reader/approve",{...proof,binding,digest}) as {digest:string;sessionId:string;expiresAt:number;proof:string};
      if(stopped)return;
      await client.request("openDocument",{...plan.file,bytes,approval},{binding,operationId:plan.operationId});
      const state=await client.request("getState",{});
      requireSame(state.binding,{...state.binding,...plan.file.destination});
      if(!state.readonly)throw Error("readonly");
      if(stopped)return;
      clearTimeout(timer);
      el.contentWindow?.postMessage({type:"galpi-reader-ready"},origin);
      show(true);
      window.addEventListener("focus",check,{signal:abort.signal});
      const poll=setInterval(check,15000);
      abort.signal.addEventListener("abort",()=>clearInterval(poll));
    }
    void load().catch(()=>reject("저장본을 열지 못했습니다. 공유 권한과 파일 상태를 확인하세요."));
    return stop;
  },[attempt,team,doc,source,grant,call]);
  return <Modal title="공유 저장본 · 읽기 전용" close={close} variant="saved-reader" closeLabel="저장본 닫기">
    <p>{name}</p>
    {error?<div role="alert">{error} <button className="secondary" onClick={()=>{fail("");retry(n=>n+1);}}>다시 열기</button></div>:
      <>
        {!ready&&<div role="status">온편집에서 저장본을 여는 중…</div>}
        <iframe key={attempt} ref={frame} title="공유 저장본" data-ready={ready} tabIndex={ready?0:-1} aria-hidden={!ready}
          sandbox="allow-scripts allow-same-origin" referrerPolicy="no-referrer" allow="clipboard-read 'none'; clipboard-write 'none'"/>
      </>}
  </Modal>;
}
